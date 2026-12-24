"""One AI step. Claude Code on the subscription first; on a confirmed usage limit only, the private subscription worker
(JSON-only steps). Never a paid API key.

run()   a JSON answer that must match the step's schema; nothing the AI writes is run. Claude works in an empty folder.
build() Claude with file and shell tools inside one folder, as a locked-down user (sandbox.sh). It cannot be handed to
        the backup worker: on a usage limit it pauses and its files are kept.

Both start Claude with an allow-listed environment and no user settings, hooks, MCP servers or skills, and both read
Claude's own startup report: if any tool beyond the named ones is live, the run is stopped at once.

Outcomes: a result, Failed (a real failure, counts as an attempt) or Paused (a confirmed limit and no backup answered:
progress is kept and the attempt is not counted).
"""
from __future__ import annotations

import base64
import contextlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import proxy  # noqa: E402
import subscription  # noqa: E402

MODEL = os.environ.get("PP_MODEL", "claude-opus-5-6")
KEEP_ENV = ("PATH", "HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP",
            "COMSPEC", "PATHEXT", "LANG", "CLAUDE_CODE_OAUTH_TOKEN")
CALLS = {}


def reset(calls=99, minutes=600):
    """A new job: nothing used yet, and this much allowed. Every call that starts counts, a refused one too: a call that ran
    for hours and then met the limit used the subscription like any other."""
    CALLS.clear()
    CALLS.update(n=0, seconds=0.0, max_calls=calls, max_seconds=minutes * 60, limited=False)


reset()


@contextlib.contextmanager
def _spend(timeout):
    """Count one call and its time. Gives the time it may take."""
    left = CALLS["max_seconds"] - CALLS["seconds"]
    if CALLS["n"] >= CALLS["max_calls"] or left < 1:
        raise Failed("this job's share of AI calls or minutes is used up")
    CALLS["n"] += 1
    t = time.monotonic()
    try:
        yield min(timeout, left)
    finally:
        CALLS["seconds"] += time.monotonic() - t


class Failed(Exception):
    """A real failure: counts towards the step's attempt cap."""


class Paused(Exception):
    """Confirmed subscription limit and no backup answered: keep progress, do not count an attempt."""


# ------------------------------------------------------------------ a small JSON-schema check (the subset we use)
def check(obj, schema, where="answer"):
    t = schema.get("type")
    if "enum" in schema and obj not in schema["enum"]:
        raise Failed(f"{where}: {obj!r} is not one of the allowed values")
    if t == "object":
        if not isinstance(obj, dict):
            raise Failed(f"{where}: not an object")
        for k in schema.get("required", []):
            if k not in obj:
                raise Failed(f"{where}: missing {k}")
        props = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            extra = set(obj) - set(props)
            if extra:
                raise Failed(f"{where}: unexpected {sorted(extra)}")
        for k, v in obj.items():
            if k in props:
                check(v, props[k], f"{where}.{k}")
    elif t == "array":
        if not isinstance(obj, list):
            raise Failed(f"{where}: not a list")
        if len(obj) < schema.get("minItems", 0) or len(obj) > schema.get("maxItems", 10 ** 9):
            raise Failed(f"{where}: {len(obj)} items is out of range")
        for i, v in enumerate(obj):
            check(v, schema.get("items", {}), f"{where}[{i}]")
    elif t == "string":
        if not isinstance(obj, str) or len(obj) < schema.get("minLength", 0) or len(obj) > schema.get("maxLength", 10 ** 9):
            raise Failed(f"{where}: not a string of the right length")
    elif t in ("number", "integer"):
        if isinstance(obj, bool) or not isinstance(obj, (int, float)) or not math.isfinite(obj) or (t == "integer" and not isinstance(obj, int)):
            raise Failed(f"{where}: not a number")
        if obj < schema.get("minimum", -1e18) or obj > schema.get("maximum", 1e18):
            raise Failed(f"{where}: {obj} is out of range")
    elif t == "boolean" and not isinstance(obj, bool):
        raise Failed(f"{where}: not true or false")
    return obj


# ------------------------------------------------------------------ Claude Code
def _claude_cmd():
    """The command that starts Claude Code. PP_CLAUDE_CMD (a JSON list) swaps in a stand-in for tests."""
    if os.environ.get("PP_CLAUDE_CMD"):
        return json.loads(os.environ["PP_CLAUDE_CMD"])
    b = os.environ.get("CLAUDE_BIN") or shutil.which("claude")
    if not b:
        raise Failed("Claude Code is not installed")
    return [b]


# Built-in tools the cloud login switches on even with --tools set (the local login does not show
# them). Denied by name; the tool lock below still throws away any answer if another one appears.
DENY = ("Monitor", "PushNotification", "RemoteTrigger", "DesignSync", "Bash", "PowerShell", "Write", "Edit",
        "NotebookEdit", "Agent", "Task", "CronCreate", "ScheduleWakeup", "WebSearch", "WebFetch")


def _stream(cmd, stdin, cwd, env, timeout, tools, halt=()):
    """Run Claude, reading its stream as it comes. halt is a command that kills what p.kill() cannot reach (a sandbox). Returns (lines, returncode, problem, had_startup_report)."""
    try:
        p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             encoding="utf-8", errors="replace", cwd=cwd, env=env)
    except OSError as e:
        raise Failed(f"Claude Code could not start ({type(e).__name__})")
    late = threading.Event()

    def kill():
        p.kill()
        if halt:
            subprocess.run(list(halt), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def stop():
        late.set()
        kill()
    timer = threading.Timer(timeout, stop)
    timer.start()
    lines, problem, init = [], None, False

    def feed():                                   # its own thread: a large message must not block the reading
        try:
            p.stdin.write(stdin + "\n")
            p.stdin.close()
        except (OSError, ValueError):
            pass
    threading.Thread(target=feed, daemon=True).start()
    try:
        for ln in p.stdout:
            lines.append(ln)
            if init or '"init"' not in ln:
                continue
            try:
                e = json.loads(ln)
            except ValueError:
                continue
            if e.get("type") == "system" and e.get("subtype") == "init":
                init = True
                extra = set(e.get("tools") or []) - {"StructuredOutput"} - set(tools)
                if extra or e.get("mcp_servers"):
                    problem = f"tool lock failed: {sorted(extra) or 'MCP servers'} were live"
                    kill()
                    break
        p.wait()
    finally:
        timer.cancel()
    if late.is_set():
        problem = f"timed out after {timeout} s"
    return lines, p.returncode, problem, init


def _flags(tools, turns):
    cmd = ["-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose", "--model", MODEL,
           "--tools", ",".join(tools), "--max-turns", str(turns), "--setting-sources", "", "--strict-mcp-config",
           "--disable-slash-commands"]
    deny = [x for x in DENY if x not in tools]
    if deny:
        cmd += ["--disallowedTools", *deny]
    if tools:
        cmd += ["--allowedTools", *tools]
    return cmd


def _message(prompt, images=()):
    content = [{"type": "text", "text": prompt}]
    for p in images:
        media = "image/png" if str(p).lower().endswith(".png") else "image/jpeg"
        content.append({"type": "image", "source": {"type": "base64", "media_type": media,
                                                    "data": base64.b64encode(Path(p).read_bytes()).decode("ascii")}})
    return json.dumps({"type": "user", "message": {"role": "user", "content": content}})


def _outcome(lines, rc, problem, init):
    """("ok", result event) | ("quota", None) | ("error", reason)"""
    if problem:
        return "error", problem
    code = subscription.classify(lines, rc)
    if code == 75:
        return "quota", None
    res = subscription.final_result(lines)
    if code != 0:
        return "error", str(res.get("result") or res.get("errors") or "no result")[:300]
    if not init:
        return "error", "no startup report, so the tool lock could not be checked"
    return "ok", res


def _login():
    if not os.environ.get("CLAUDE_CODE_OAUTH_TOKEN") and not os.environ.get("PP_LOCAL_LOGIN"):
        raise Failed("Claude subscription login missing")


def claude(prompt, schema, images=(), tools=(), turns=12, timeout=1800):
    """Returns ("ok", obj) | ("quota", None) | ("error", reason)."""
    _login()
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV}
    with _spend(timeout) as timeout, tempfile.TemporaryDirectory(prefix="pp-agent-", ignore_cleanup_errors=True) as cwd:
        got = _stream([*_claude_cmd(), *_flags(tools, turns), "--json-schema", json.dumps(schema)],
                      _message(prompt, images), cwd, env, timeout, tools)
    status, res = _outcome(*got)
    if status != "ok":
        return status, res
    obj = res.get("structured_output")
    if obj is None:
        try:
            obj = json.loads(res.get("result", ""))
        except ValueError:
            return "error", "no structured answer"
    return "ok", obj


BUILD_TOOLS = ("Bash", "Read", "Write", "Edit", "Glob", "Grep")


def build(prompt, cwd, prefix=(), turns=400, timeout=3 * 3600, sock="/box/proxy/sock", halt=()):
    """Claude works on the files in cwd. prefix is the sandbox command. The login never goes in: it stays in this process,
    which runs the proxy that the sandbox talks to (proxy.py). Raises Paused on a confirmed limit."""
    _login()
    env = {k: v for k, v in os.environ.items() if k in KEEP_ENV and k != "CLAUDE_CODE_OAUTH_TOKEN"}
    env.update({k: os.environ[k] for k in ("pythonLocation", "PP_BOX_USER") if k in os.environ})
    with _spend(timeout) as timeout, proxy.Proxy(os.environ["CLAUDE_CODE_OAUTH_TOKEN"], sock):
        env["PP_BOX_SECONDS"] = str(int(timeout) + 5)       # the second lock on time
        got = _stream([*prefix, *_claude_cmd(), *_flags(BUILD_TOOLS, turns)], _message(prompt), str(cwd), env, timeout,
                      BUILD_TOOLS, halt)
    status, res = _outcome(*got)
    if status == "quota":
        raise Paused("scene: Claude limit reached; this step cannot be handed over, so it waits")
    if status == "error":
        raise Failed(f"scene: {res}")
    return res


RELAY_LIMIT = 56_000   # private_relay sends a request inline only under 60 000 base64 characters; AI jobs have no
                       # write token for its larger-attachment route, so pictures are shrunk to fit


def relay_size(text, images):
    import zlib
    body = json.dumps({"prompt": text, "images": [base64.b64encode(Path(p).read_bytes()).decode() for p in images],
                       "search": True}, ensure_ascii=False).encode()
    return len(base64.b64encode(b"x" * 28 + zlib.compress(body)))


def fit_pictures(text, images, workdir):
    """One contact sheet of all the pictures, as small as needed to fit the private worker's inline limit."""
    if not images:
        return [], text
    from PIL import Image
    ims = [Image.open(p).convert("RGB") for p in images]
    cols = min(4, len(ims))
    rows = (len(ims) + cols - 1) // cols
    for w, q in ((200, 55), (160, 45), (120, 40), (96, 35)):
        h = int(w * ims[0].height / ims[0].width)
        sheet = Image.new("RGB", (cols * w, rows * h), "white")
        for i, im in enumerate(ims):
            sheet.paste(im.resize((w, h)), ((i % cols) * w, (i // cols) * h))
        out = Path(workdir) / "sheet.jpg"
        sheet.save(out, quality=q)
        note = (text + f"\n\n(The pictures come as ONE contact sheet: image k is in reading order, left to right, "
                       f"{cols} per row.)")
        if relay_size(note, [out]) <= RELAY_LIMIT:
            return [out], note
    if relay_size(text, []) <= RELAY_LIMIT:
        return [], text + "\n\n(The pictures could not be sent this time; judge from the words, and say so.)"
    raise RuntimeError("the request is too large for the private worker")


def backup(prompt, schema, images=(), search=False):
    """The private worker (Grok, then Codex). Data only."""
    text = (prompt + "\n\nReturn only one JSON object, no markdown fences, that matches this JSON schema exactly:\n"
            + json.dumps(schema))
    with tempfile.TemporaryDirectory(prefix="pp-relay-") as tmp:
        imgs, text = fit_pictures(text, list(images), tmp)
        out = subscription.call(text, images=tuple(str(p) for p in imgs), search=search)
    out = out.strip()
    if out.startswith("```"):
        out = out.strip("`").split("\n", 1)[-1]
    return json.loads(out)


def run(name, prompt, schema, images=(), tools=(), search=False, turns=12, timeout=1800, handover=True):
    """Returns (obj, provider). Raises Failed or Paused."""
    # once this job has met the limit, a step that can be handed over goes straight to the backup
    status, val = ("quota", None) if CALLS["limited"] and handover else claude(prompt, schema, images, tools, turns, timeout)
    if status == "ok":
        return check(val, schema, name), "claude"
    if status == "error":
        raise Failed(f"{name}: {val}")
    CALLS["limited"] = True
    if not handover:
        raise Paused(f"{name}: Claude limit reached; this step needs the full pictures, so it waits for Claude")
    print(f"::warning::{name}: Claude subscription limit confirmed; asking the private worker (Grok, then Codex).")
    if not os.environ.get("SUBSCRIPTION_DISPATCH_TOKEN"):
        raise Paused(f"{name}: Claude limit reached and the private worker is not set up here")
    try:
        with _spend(timeout):
            obj = backup(prompt, schema, images, search)
    except Failed:
        raise
    except Exception as e:  # every backup provider unavailable or unusable: pause, keep progress
        raise Paused(f"{name}: Claude limit reached and the private worker gave no usable answer ({str(e)[:160]})")
    return check(obj, schema, name), "backup"   # an answer that does not fit is a real failure, counted
