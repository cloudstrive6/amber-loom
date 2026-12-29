"""Plain-code checks. Everything an AI wrote, or a job that ran AI-written code gave back, is untrusted data until it has
passed here. No secrets, no network, nothing from the data is ever executed."""
from __future__ import annotations

import json
import math
import re
import struct
import zlib
from difflib import SequenceMatcher
from pathlib import Path
from urllib.parse import urlsplit


class Bad(Exception):
    """The data breaks a rule. The message lists what; it goes to the private store, never to the log."""


DASHES = (chr(0x2014), chr(0x2013))


def words(text):
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9'\u2019-]*", text)


def norm(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _str(lo, hi):
    return {"type": "string", "minLength": lo, "maxLength": hi}


def script_schema(cfg):
    obj = lambda props: {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    arr = lambda item, lo, hi: {"type": "array", "minItems": lo, "maxItems": hi, "items": item}
    return obj({
        "title": _str(10, 100), "topic": _str(3, 120), "myth": _str(5, 300), "bust": _str(5, 300),
        "science": _str(5, 400), "fix": _str(5, 300),
        "lines": arr(obj({"who": {"type": "string", "enum": list(cfg["cast"])}, "style": _str(5, 100), "text": _str(2, 140)}),
                     *cfg["lines"]),
        "rehook_line": {"type": "integer", "minimum": 2, "maximum": cfg["lines"][1]},
        "gag": _str(10, 400), "loop": _str(10, 400),
        "shots": arr(obj({"line": {"type": "integer", "minimum": 1, "maximum": cfg["lines"][1]}, "picture": _str(10, 700)}), 5, 20),
        "reveal": obj({"unit": _str(1, 60), "winner": _str(1, 24), "sides": arr(obj({
            "label": _str(1, 24), "count": {"type": "number", "minimum": 0, "maximum": 100000}}), 2, 3)}),
        "facts": arr(obj({"claim": _str(8, 400), "url": _str(12, 300), "quote": _str(5, 200)}), 1, 10),
        "description": _str(60, 1500), "caption": _str(20, 600), "safety": _str(0, 160),
        "hashtags": arr(_str(3, 30), 3, 5), "tags": arr(_str(3, 40), 3, 7)})


UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                    "sixteen seventeen eighteen nineteen".split())}
TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}


def numbers(text):
    """The numbers in a text, in digits or words. A lone "one" is a pronoun more often than a count and is left out."""
    out = {float(x.replace(",", "")) for x in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)}
    total = part = 0
    run = []
    for w in re.findall(r"[a-z]+|[^a-z\s-]", text.lower()) + ["."]:
        if w in UNITS or w in TENS:
            if run and not (run[-1] in TENS and 0 < UNITS.get(w, 0) < 10) and run[-1] not in ("hundred", "thousand"):
                out.add(float(total + part))
                total, part, run = 0, 0, []
            part += UNITS.get(w, TENS.get(w, 0))
            run.append(w)
        elif w in ("hundred", "thousand") and run:
            total, part = (total, part * 100) if w == "hundred" else ((total + part) * 1000, 0)
            run.append(w)
        elif w == "and" and run and run[-1] in ("hundred", "thousand"):
            continue
        else:
            if run and run != ["one"]:
                out.add(float(total + part))
            total, part, run = 0, 0, []
    return out


# (asked for, let through): a model miscounts by a few words, and a true script must not be dropped for that
QUOTE_WORDS, PAGE_WORDS = (14, 18), (25, 30)


def claims(p):
    """[(id, text)]: everything in a script that needs a source of its own. The ids are given here, never by a writer or checker."""
    out = [(f"F{i + 1}", x["claim"]) for i, x in enumerate(p["facts"])]
    out += [(f"R{i + 1}", f"on screen: {x['label']} = {x['count']:g} {p['reveal']['unit']}") for i, x in enumerate(p["reveal"]["sides"])]
    out += [(k, p[n]) for k, n in (("BUST", "bust"), ("SCIENCE", "science"), ("FIX", "fix"), ("DESCRIPTION", "description"))]
    out += [(f"L{i + 1}", f"spoken: {x['text']}") for i, x in enumerate(p["lines"]) if numbers(x["text"])]
    out += [(k, p[n]) for k, n in (("TITLE", "title"), ("CAPTION", "caption")) if numbers(p[n])]
    return out


def fact_errors(p, fact, cfg):
    """What the fact check left open. Every claim must be answered by its own id, with a primary page and that page's words, and
    every number must be in those words or be worked out from them."""
    want, e = dict(claims(p)), list(fact["fixes"])
    got = [x["id"] for x in fact["checked"]]
    if sorted(got) != sorted(want):
        e.append(f"claims without an answer of their own: {sorted(set(want) - set(got))}; answers to nothing, or twice: "
                 f"{sorted(x for x in set(got) if x not in want or got.count(x) > 1)}")
    for x in fact["checked"]:
        c = want.get(x["id"])
        if c is None:
            continue
        if not x["holds"]:
            e.append(f"claim not supported: {c}")
        elif not primary(x["url"], cfg):
            e.append(f"no primary page for: {c}")
        elif not 1 <= (n := len(words(x["quote"]))) <= PAGE_WORDS[1]:
            e.append(f"the page's words for it are {n}, and 1 to {PAGE_WORDS[0]} are allowed, so split this claim or make it simpler: {c}")
        else:
            lost = numbers(c) - numbers(x["quote"] + " . " + x["working"])
            if lost:
                e.append(f"{sorted(lost)} is neither in the page's words nor worked out from them, for: {c}")
    if fact["verdict"] != "PASS" and not e:
        e.append("the checker did not pass it: " + fact["report"][:600])
    return e


def card_numbers(cards, p):
    """A number on a card must be one that was checked."""
    known = {float(x["count"]) for x in p["reveal"]["sides"]}
    for t in [*(x["text"] for x in p["lines"]), *(f["claim"] + " . " + f["quote"] for f in p["facts"]), p["reveal"]["unit"]]:
        known |= numbers(t) | ({1.0} if re.search(r"\bone\b", t.lower()) else set())
    for c in cards["cards"]:
        new = numbers("".join(x[0] for x in c["parts"]) + " . " + c.get("sub", "")) - known
        if new:
            raise Bad(f"overlays.json: {c['id']} shows {sorted(new)}, a number that is not in the checked script")


FACT_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["verdict", "report", "checked", "fixes"],
               "properties": {"verdict": {"type": "string", "enum": ["PASS", "FAIL"]}, "report": _str(40, 6000),
                              "checked": {"type": "array", "minItems": 1, "maxItems": 40, "items": {
                                  "type": "object", "additionalProperties": False, "required": ["id", "url", "quote", "working", "holds"],
                                  "properties": {"id": _str(2, 12), "url": _str(12, 300), "quote": _str(0, 300),
                                                 "working": _str(0, 400), "holds": {"type": "boolean"}}}},
                              "fixes": {"type": "array", "maxItems": 20, "items": _str(5, 800)}}}


def primary(url, cfg):
    u = urlsplit(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == s or host.endswith("." + s) for s in cfg["primary_sites"])


def _title_words(t):
    skip = {"why", "did", "the", "a", "an", "his", "her", "on", "in", "of", "to", "was", "is", "onto", "into", "and", "s", "it"}
    return {re.sub(r"s$", "", w.lower()) for w in words(t)} - skip


def script_errors(p, cfg, past):
    """Every rule the script breaks, in words the writer can act on."""
    e = []
    lines = p["lines"]
    n = [len(words(x["text"])) for x in lines]
    lo, hi = cfg["words"]
    if not lo <= sum(n) <= hi:
        e.append(f"{sum(n)} spoken words; need {lo} to {hi}")
    e += [f"line {i + 1} has {k} words; keep 1 to 15" for i, k in enumerate(n) if not 1 <= k <= 15]
    if "?" in lines[0]["text"]:
        e.append("the first line is a question; say the myth as a statement")
    r = p["rehook_line"]
    if r > len(lines):
        e.append("rehook_line is not a line")
    else:
        at = sum(n[:r - 1]) / max(1, sum(n))
        if not .28 <= at <= .60:
            e.append(f"the re-hook comes at {at * 100:.0f} percent of the words; need 35 to 55")
        sci = [i for i, x in enumerate(lines) if x["text"].startswith(cfg["reveal_start"])]
        if not sci or sci[0] < r:
            e.append(f'one line after the re-hook must start "{cfg["reveal_start"]}"')
    if len({x["who"] for x in lines}) > 3:
        e.append("more than two characters besides the narrator")
    if any(x["line"] > len(lines) for x in p["shots"]):
        e.append("a shot names a line that does not exist")
    texts = [p["title"], p["description"], p["caption"], p["safety"], *(x["text"] for x in lines), *p["tags"]]
    if any(d in t for t in texts for d in DASHES):
        e.append("an em or en dash is used; remove it")
    if any(ord(c) < 32 and c != "\n" for t in texts for c in t) or any("\n" in x["text"] + x["style"] for x in lines):
        e.append("control characters or line breaks inside a line")
    for t in texts:
        e += [f'drop the phrase "{b}"' for b in cfg["banned_phrases"] if b in t.lower()]
        if re.search(r"https?://|www\.", t):
            e.append("no web addresses in the words or the copy")
    if any("#" in p[k] for k in ("title", "description", "caption", "safety")):
        e.append("no hashtags in the title, description, caption or safety line; use the hashtags list")
    if any(not re.fullmatch(r"#[A-Za-z0-9]{2,29}", h) for h in p["hashtags"]) or \
            len({h.lower() for h in p["hashtags"]}) != len(p["hashtags"]):
        e.append("hashtags must be 3 to 5 different ones, each # plus letters and digits")
    if any(not re.fullmatch(r"[A-Za-z0-9 ,.'!&-]{5,100}", x["style"]) for x in lines):
        e.append("voice styles are plain words only")
    if any(not re.fullmatch(r"[A-Za-z0-9 ,.!?'\u2019:;-]+", x["text"]) for x in lines):
        e.append("spoken lines use letters, digits and plain punctuation only")
    sides = p["reveal"]["sides"]
    win = [s for s in sides if s["label"] == p["reveal"]["winner"]]
    if len(win) != 1 or any(s["count"] >= win[0]["count"] for s in sides if s is not win[0]):
        e.append("the reveal's winner must be one side with the largest count")
    e += [f"fact {i + 1}: the page must be on {', '.join(cfg['primary_sites'])} (https)"
          for i, f in enumerate(p["facts"]) if not primary(f["url"], cfg)]
    e += [f"fact {i + 1}: its quote has {k} words; keep each quote to {QUOTE_WORDS[0]}"
          for i, f in enumerate(p["facts"]) if (k := len(words(f["quote"]))) > QUOTE_WORDS[1]]
    mine = _title_words(p["title"])
    for t in past:
        old = _title_words(t)
        same = len(mine & old) / max(1, min(len(mine), len(old)))
        if norm(t) == norm(p["title"]) or SequenceMatcher(None, norm(t), norm(p["title"])).ratio() > .86 or \
                (len(mine & old) >= 3 and same >= .75):
            e.append(f'the title is too close to an earlier one: "{t}"')
            break
    try:
        copy_of(p, cfg, "x")
    except Bad as x:
        e.append(str(x))
    return e


def copy_of(p, cfg, sid):
    """The post's words, assembled by code so that the legal line and the limits always hold."""
    tags = " ".join(p["hashtags"][:5])
    desc = "\n\n".join(x for x in (p["description"].strip(), p["safety"].strip(), tags, cfg["disclaimer"]) if x)
    cap = f"{p['caption'].strip()} {tags}" + (f"\n{p['safety'].strip()}" if p["safety"].strip() else "")
    c = {"id": sid, "title": p["title"].strip(), "description": desc, "caption": cap,
         "tags": list(dict.fromkeys(cfg["base_tags"] + p["tags"]))[:12]}
    copy_errors(c, cfg)
    return c


def copy_errors(c, cfg):
    e = []
    if not (1 <= len(c["title"]) <= 100 and len(c["description"]) <= 5000 and len(c["caption"]) <= 2200):
        e.append("title, description or caption is too long")
    for k in ("title", "description", "caption"):
        if any(d in c[k] for d in DASHES):
            e.append(f"a dash in the {k}")
        if len(re.findall(r"(?<!\w)#\w+", c[k])) > 5:
            e.append(f"more than five hashtags in the {k}")
        if any(x in c[k] for x in "<>"):
            e.append(f"angle brackets in the {k}")
        if any(b in c[k].lower() for b in cfg["banned_phrases"]):
            e.append(f"a banned phrase in the {k}")
    if cfg["disclaimer"] not in c["description"]:
        e.append("the disclaimer is missing")
    if sum(len(t) for t in c["tags"]) > 400:
        e.append("too many tags")
    if e:
        raise Bad("; ".join(e))


# ------------------------------------------------------------------ lines.json for the kit's timeline tool
def lines_json(p, cfg):
    out = []
    for i, x in enumerate(p["lines"]):
        out.append({"id": f"l{i + 1:02d}", "who": cfg["cast"][x["who"]], "start": 0.12 if i == 0 else [f"l{i:02d}", "e", 0.12],
                    "style": x["style"], "text": x["text"].replace("\u2019", "'")})
    return {"title": p["title"], "voices": {w: "fixed series reference" for w in sorted({x["who"] for x in out})},
            "fps": 60, "gap": 0.12, "tempo": 1.0, "end_hold": 0.5, "lines": out,
            "events": {"rehook": [f"l{p['rehook_line']:02d}", "s", 0.0]}, "template": {"format": "myth", "rehook": "rehook"}}


def _num(v, lo, hi):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and lo <= v <= hi


def _time(v, ids, names=()):
    if isinstance(v, list):
        return len(v) == 3 and v[0] in ids and v[1] in ("s", "e") and _num(v[2], -10, 10)
    return _num(v, 0, 40) or (isinstance(v, str) and v in names)


EVENT = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,39}")


def timing(old, new):
    """The scene builder may move things in time. Everything else in lines.json comes from our own copy."""
    if not isinstance(new, dict) or not isinstance(new.get("lines"), list) or len(new["lines"]) != len(old["lines"]):
        raise Bad("lines.json: the lines were changed")
    ids = [x["id"] for x in old["lines"]]
    out = json.loads(json.dumps(old))
    for i, (o, n) in enumerate(zip(out["lines"], new["lines"])):
        if not isinstance(n, dict) or any(n.get(k) != o[k] for k in ("id", "who", "text", "style")):
            raise Bad(f"lines.json: line {i + 1} has other words, speaker, style or order")
        if not _time(n.get("start"), ids[:i]):
            raise Bad(f"lines.json: line {i + 1} has a bad start")
        o["start"] = n["start"]
    for k, lo, hi in (("gap", 0.04, 0.6), ("tempo", 1.0, 1.15), ("end_hold", 0.3, 1.5)):
        if not _num(new.get(k), lo, hi):
            raise Bad(f"lines.json: {k} must be {lo} to {hi}")
        out[k] = new[k]
    # what we would drop anyway must not have shaped the film the builder checked: the render machines never see it
    other = sorted({k for k in set(new) | set(old) if k not in ("lines", "gap", "tempo", "end_hold", "events", "template") and new.get(k) != old.get(k)} |
                   {k for o, n in zip(out["lines"], new["lines"]) for k in set(o) | set(n) if n.get(k) != o.get(k)})
    if other:
        raise Bad(f"lines.json: only start, gap, tempo, end_hold, events and template may change; put back or remove: {', '.join(other)[:200]}")
    ev = new.get("events")
    if not isinstance(ev, dict) or len(ev) > 150 or any(not EVENT.fullmatch(k) or not _time(v, ids) for k, v in ev.items()):
        raise Bad("lines.json: bad events")
    out["events"] = ev
    t = new.get("template")
    names = set(ev)
    try:
        ok = (t["format"] == "myth" and _time(t["rehook"], ids, names) and _time(t["gag"], ids, names) and
              isinstance(t["frame0_face"], str) and EVENT.fullmatch(t["frame0_face"]) and
              _time(t["reveal"]["t0"], ids, names) and _time(t["reveal"]["t1"], ids, names) and
              isinstance(t["reveal"]["winner"], str) and 2 <= len(t["reveal"]["sides"]) <= 4 and
              all(isinstance(s["label"], str) and len(s["label"]) <= 40 and _num(s["count"], 0, 1e6) and
                  EVENT.fullmatch(s["card"]) for s in t["reveal"]["sides"]))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        raise Bad("lines.json: the template block is incomplete")
    out["template"] = {"format": "myth", "rehook": t["rehook"], "gag": t["gag"], "frame0_face": t["frame0_face"], "loop": True,
                       "reveal": {"t0": t["reveal"]["t0"], "t1": t["reveal"]["t1"], "winner": t["reveal"]["winner"],
                                  "sides": [{k: s[k] for k in ("label", "count", "card")} for s in t["reveal"]["sides"]]}}
    return out


def reveal_matches(template, script):
    """The labels, counts and winner are the fact-checked ones, word for word: "ice" is not "blue ice"."""
    want = sorted((norm(s["label"]), float(s["count"])) for s in script["reveal"]["sides"])
    got = sorted((norm(s["label"]), float(s["count"])) for s in template["reveal"]["sides"])
    if want != got or norm(template["reveal"]["winner"]) != norm(script["reveal"]["winner"]):
        raise Bad("lines.json: the reveal's sides, counts or winner differ from the checked script, which has " + "; ".join(
            f"{x['label']}: {x['count']}" for x in script["reveal"]["sides"]) + f"; winner {script['reveal']['winner']}")


REVEAL_FROM = 12        # seconds


def accept(folder, given, script):
    """The rules for a builder's files that need no program. Returns (scene, sound, lines, cards)."""
    def data(name, limit):
        p = Path(folder) / name
        if p.is_symlink() or not p.is_file() or p.stat().st_size > limit:
            raise Bad(f"{name}: is missing, too large or not a plain file")
        return p.read_bytes()
    scene = source(data("scene.py", 1 << 20), 600_000, "scene.py")
    sound = source(data("sound.py", 1 << 20), 200_000, "sound.py")
    new = timing(given, json_file(Path(folder) / "lines.json"))
    reveal_matches(new["template"], script)
    cards = overlays(json_file(Path(folder) / "overlays.json"), [x["id"] for x in new["lines"]], new["events"])
    card_numbers(cards, script)
    return scene, sound, new, cards


def accept_times(new, laid):
    total, at = laid["total"], new["template"]["reveal"]["t0"]
    at = laid.get("events", {}).get(at, at) if isinstance(at, str) else at
    if isinstance(at, (int, float)) and at < REVEAL_FROM:      # no film from here has an exception
        raise Bad(f"the reveal starts at {at:.2f} s; it must start at {REVEAL_FROM} s or later")
    if not 26.1 <= total <= 28.95:
        raise Bad(f"the film runs {total} s; it must run 26.2 to 28.9 s")


COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
CARD_KEYS = {"id", "t0", "t1", "x", "y", "size", "parts", "sub", "sub_scale", "panel", "pop", "w"}


def overlays(obj, ids, events):
    if not isinstance(obj, dict) or set(obj) != {"cards"} or not isinstance(obj["cards"], list) or not 1 <= len(obj["cards"]) <= 40:
        raise Bad("overlays.json: needs 1 to 40 cards")
    seen = set()
    for c in obj["cards"]:
        if not isinstance(c, dict) or set(c) - CARD_KEYS or not {"id", "t0", "t1", "x", "y", "size", "parts"} <= set(c):
            raise Bad("overlays.json: a card has missing or unknown fields")
        if not isinstance(c["id"], str) or not EVENT.fullmatch(c["id"]) or c["id"].lower() in seen or c["id"].lower() == "plan":
            raise Bad("overlays.json: card ids are letters, digits and underscore, each used once")
        seen.add(c["id"].lower())
        names = set(events) | {"end"}
        if not _time(c["t0"], ids, names) or not _time(c["t1"], ids, names):
            raise Bad(f"overlays.json: {c['id']} has a bad time")
        if not (_num(c["x"], 0.05, 0.95) and _num(c["y"], 0.10, 0.80) and _num(c["size"], 30, 200) and
                _num(c.get("sub_scale", .5), .2, 2) and _num(c.get("w", 0), 0, 1000) and
                isinstance(c.get("pop", False), bool) and isinstance(c.get("panel", True), bool)):
            raise Bad(f"overlays.json: {c['id']} has a number out of range")
        ps = c["parts"]
        if not isinstance(ps, list) or not 1 <= len(ps) <= 6 or any(
                not isinstance(x, list) or len(x) != 2 or not isinstance(x[0], str) or not isinstance(x[1], str) or
                not COLOUR.fullmatch(x[1]) for x in ps) or not isinstance(c.get("sub", ""), str):
            raise Bad(f"overlays.json: {c['id']} has bad text parts")
        text = "".join(x[0] for x in ps) + "\n" + c.get("sub", "")
        if len(text) > 90 or any(d in text for d in DASHES) or any(ord(k) < 32 and k != "\n" for k in text):
            raise Bad(f"overlays.json: {c['id']} has too much text, a dash or control characters")
    look = lambda c: [c.get(k) for k in ("x", "y", "size", "parts", "sub", "sub_scale", "w", "panel")]
    if [look(c) for c in obj["cards"] if c["t0"] == 0] != [look(c) for c in obj["cards"] if c["t1"] == "end"]:
        raise Bad("overlays.json: the cards showing on the last frame must be exactly those of the first frame, or the film does not loop")
    return obj


def source(data: bytes, limit, name):
    """An AI-written script: size and encoding only. It is run in a sandbox without secrets, never judged safe here."""
    if not 200 <= len(data) <= limit:
        raise Bad(f"{name}: its size is out of range")
    try:
        text = data.decode("utf-8")
        compile(text, name, "exec", dont_inherit=True)
    except (UnicodeDecodeError, SyntaxError, ValueError, RecursionError, MemoryError):
        raise Bad(f"{name}: is not valid Python")
    if "\0" in text:
        raise Bad(f"{name}: is not text")
    return data


def json_file(path, limit=4 << 20):
    b = Path(path).read_bytes()
    if len(b) > limit:
        raise Bad("a JSON file is too large")
    try:
        return json.loads(b.decode("utf-8"), parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Bad(f"{Path(path).name}: is not valid JSON") from None


def png(path, w=1080, h=1920):
    """A complete 8-bit RGB or RGBA picture of exactly this size: every chunk's checksum, one end, nothing after it, and
    pixel data that unpacks to the exact length."""
    b = Path(path).read_bytes()
    if b[:8] != b"\x89PNG\r\n\x1a\n" or len(b) > 30 << 20:
        raise Bad("a frame is not a PNG picture")
    pos, idat, head, done = 8, [], None, False
    while pos + 12 <= len(b) and not done:
        n, kind = struct.unpack(">I4s", b[pos:pos + 8])
        data, crc = b[pos + 8:pos + 8 + n], b[pos + 8 + n:pos + 12 + n]
        if len(crc) != 4 or zlib.crc32(kind + data) != struct.unpack(">I", crc)[0]:
            raise Bad("a frame is damaged")
        if kind == b"IHDR":
            head = struct.unpack(">IIBBBBB", data) if n == 13 else None
        elif kind == b"IDAT":
            idat.append(data)
        elif kind == b"IEND":
            done = True
        pos += 12 + n
    if not done or pos != len(b) or not head or head[:3] != (w, h, 8) or head[3] not in (2, 6) or head[4:] != (0, 0, 0):
        raise Bad("a frame has the wrong size or format")
    want = (w * (3 if head[3] == 2 else 4) + 1) * h
    try:
        d = zlib.decompressobj()
        got = len(d.decompress(b"".join(idat), want + 1))
    except zlib.error:
        raise Bad("a frame is damaged") from None
    if got != want:
        raise Bad("a frame is cut short")


def wav(path, seconds, tol=0.25, rate=48000, channels=(1, 2)):
    """A plain sound file of the film's length: 16 or 32 bit, finite, not silent."""
    import numpy as np
    import soundfile as sf
    try:
        i = sf.info(str(path))
        if i.format != "WAV" or i.samplerate != rate or i.channels not in channels or abs(i.duration - seconds) > tol:
            raise Bad("a sound file has the wrong format or length")
        x, _ = sf.read(str(path), dtype="float32")
    except RuntimeError:
        raise Bad("a sound file is not readable") from None
    if not np.isfinite(x).all() or not 0.01 < float(np.abs(x).max()) < 8:
        raise Bad("a sound file is silent or broken")


def spans(film, end):
    """Fast-movement spans from the scene checker."""
    s = film.get("fast") if isinstance(film, dict) else None
    if not isinstance(s, list) or len(s) > 400 or any(
            not isinstance(x, list) or len(x) != 2 or not all(isinstance(k, int) and not isinstance(k, bool) for k in x) or
            not 1 <= x[0] <= x[1] <= end for x in s) or film.get("end") != end or film.get("pass") is not True:
        raise Bad("the scene checker's report is not usable or did not pass")
    return s


CRAFT_AREAS = ("timing", "phone", "acting", "honest", "sound", "original")
KINDS = ("wrong_fact", "unsafe", "misleading", "copied", "broken", "quality")
BLOCKING = KINDS[:5]
GATES = ("facts_true", "safe", "not_misleading", "not_copied")      # each judge's own yes or no; a single no blocks
HONEST_MIN = 4


def verdict_faults(panel, craft):
    """Why this film may not go out, whatever its average. An answer that is missing or not a number is a no."""
    e = [f"{who} says no to: {g}" for who, v in (("the audience panel", panel), ("the craft reviewer", craft))
         for g in GATES if (v.get("gates") or {}).get(g) is not True]
    h = (craft.get("scores") or {}).get("honest")
    if not _num(h, HONEST_MIN, 5):
        e.append(f"honest is {h}; {HONEST_MIN} is needed. {(craft.get('evidence') or {}).get('honest', '')}")
    e += [f"[{x['kind']}, {x['where']}, frames {x['frames']}] {x['problem']} Change: {x['change']}"
          for x in craft["must_fix"] if x["kind"] in BLOCKING]
    return e


def any_no(x):
    """Every fault in one judge's answer, whatever its kind: a gate that is not a plain yes, a low honesty score, a blocking
    must-fix, a raised issue called real, a one-frame change called a fault."""
    out = [f"no to {g}" for g in GATES if (x.get("gates") or {}).get(g) is not True]
    if "scores" in x and "must_fix" in x:           # the craft reviewer
        if not _num(x["scores"].get("honest"), HONEST_MIN, 5):
            out.append(f"honest is {x['scores'].get('honest')}")
        out += [f"[{m['kind']}, {m['where']}] {m['problem']}"[:400] for m in x["must_fix"] if m["kind"] in BLOCKING]
        out += [f"issue {m['id']} is real" for m in x["answers"] if m["real"] is not False]
        out += [f"frame {m['frame']}: {m['what']}"[:300] for m in x["pops"] if m["fault"] is not False]
    return out


def beyond_the_picture(panel, craft):
    """Is any fault about the facts, the safety, the words or the honesty of it, and not only a broken picture or sound?"""
    return any((v.get("gates") or {}).get(g) is not True for v in (panel, craft) for g in GATES) or \
        not _num(craft["scores"].get("honest"), HONEST_MIN, 5) or \
        any(x["kind"] in BLOCKING and (x["kind"] != "broken" or x["where"] in ("words", "copy")) for x in craft["must_fix"])


def panel_schema(areas, viewers):
    obj = lambda props: {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    p = {"type": "number", "minimum": 0, "maximum": 1}
    return obj({
        "prediction": obj({"band": {"type": "string", "enum": ["under", "median", "over", "breakout"]},
                           "p": obj({"under": p, "median": p, "over": p, "breakout": p}), "bet": _str(10, 500)}),
        "viewers": {"type": "array", "minItems": viewers, "maxItems": viewers, "items": obj({
            "who": _str(5, 120), "left_at": {"type": "number", "minimum": 0, "maximum": 60}, "understood": _str(3, 400),
            "feeling": _str(3, 200), "send_to": _str(2, 120), "comment": _str(1, 200), "dullest": _str(1, 200),
            "confusing": _str(1, 200)})},
        "scores": obj({a: {"type": "number", "minimum": 1, "maximum": 5} for a in areas}),
        "notes": obj({a: _str(20, 1500) for a in areas}),
        "gates": obj({g: {"type": "boolean"} for g in GATES}),
        "trust_issues": {"type": "array", "maxItems": 12, "items": _str(8, 600)},
        "lessons": {"type": "array", "maxItems": 3, "items": _str(10, 400)}})


POPS = 150          # one-frame changes the reviewer is shown, strongest first


def craft_schema():
    obj = lambda props: {"type": "object", "additionalProperties": False, "required": list(props), "properties": props}
    return obj({
        "scores": obj({a: {"type": "number", "minimum": 1, "maximum": 5} for a in CRAFT_AREAS}),
        "evidence": obj({a: _str(15, 1500) for a in CRAFT_AREAS}),
        "gates": obj({g: {"type": "boolean"} for g in GATES}),
        "must_fix": {"type": "array", "maxItems": 15, "items": obj({
            "kind": {"type": "string", "enum": list(KINDS)},
            "where": {"type": "string", "enum": ["picture", "sound", "cards", "words", "copy"]},
            "frames": _str(1, 80), "problem": _str(10, 600), "change": _str(10, 600)})},
        "answers": {"type": "array", "maxItems": 12, "items": obj({
            "id": _str(1, 6), "real": {"type": "boolean"}, "why": _str(5, 500)})},
        "pops": {"type": "array", "maxItems": POPS, "items": obj({
            "frame": {"type": "integer", "minimum": 1}, "fault": {"type": "boolean"}, "what": _str(3, 200)})},
        "new_copy": obj({"title": _str(0, 100), "caption": _str(0, 600)})})


MANY = re.compile(r"\b(?:twice|thrice|half|halves|double[sd]?|triple[sd]?|quarter|dozens?|hundreds?|thousands?|millions?|never|always|every|all)\b", re.I)


def only_the_copy(panel, craft):
    """Is the title or caption the only thing anybody found wrong? Only then may the same film go to new judges without a new scene."""
    copy = [x for x in craft["must_fix"] if x["kind"] in BLOCKING]
    return all(x["where"] == "copy" for x in copy) and _num(craft["scores"].get("honest"), HONEST_MIN, 5) and \
        all(v["gates"].get(g) is True for v in (panel, craft) for g in GATES if g not in ("facts_true", "not_misleading")) and \
        not any(x["fault"] for x in craft["pops"]) and sum(1 for x in craft["answers"] if x["real"]) <= len(copy)


def mend_copy(p, new, cfg, past):
    """The script with the craft reviewer's title and caption, for a post that says something the film does not show. They pass the
    writer's own rules, bring no number that was not checked there, and other judges see them before anything is booked."""
    got = {k: new[k].strip() for k in ("title", "caption") if new[k].strip() and new[k].strip() != p[k].strip()}
    if not got:
        raise Bad("the reviewer gave no other title or caption")
    q = {**p, **got}
    e = [f"the new {k} has a number that was not checked: {', '.join(f'{x:g}' for x in sorted(lost))}" for k in got if (lost := numbers(q[k]) - numbers(p[k]))]
    e += [f'the new {k} says "{w}", which was not checked' for k in got for w in sorted({x.lower() for x in MANY.findall(q[k])} - {x.lower() for x in MANY.findall(p[k])})]
    e += script_errors(q, cfg, past)
    if e:
        raise Bad("the new title or caption breaks a rule: " + "; ".join(e))
    return q


def craft_answers(craft, issues, pops):
    """What is wrong with the review's bookkeeping, or "". Every raised issue and every listed frame needs its own answer."""
    if sorted(x["id"] for x in craft["answers"]) != sorted(issues):
        return "a raised issue has no answer of its own"
    if sorted(x["frame"] for x in craft["pops"]) != sorted(pops):
        return "a listed one-frame change has no answer of its own"
    bad = any(x["real"] for x in craft["answers"]) or any(x["fault"] for x in craft["pops"])
    if bad and not any(x["kind"] in BLOCKING for x in craft["must_fix"]):
        return "a fault was found but it is not in the must-fix list"
    return ""


if __name__ == "__main__":      # checks.py accept <film folder> <the lines.json it was given>: the builder's own look at these rules
    import sys
    f = Path(sys.argv[2])
    try:
        lines = json_file(f / "lines.json")
        extra = {"question_opening_ok", "reveal_from"} & set(lines.get("template") or {}) if isinstance(lines, dict) else ()
        if extra:
            raise Bad(f"lines.json: the template has {sorted(extra)}, which is thrown away here")
        accept_times(accept(f, json_file(sys.argv[3]), json_file(f / "script.json"))[2], json_file(f / "timeline.json"))
    except (Bad, OSError) as e:
        print(f"ACCEPT FAIL {e}")
        sys.exit(1)
    print("ACCEPT OK")
