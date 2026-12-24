"""Chooses the best voice take for each line. The takes come from a job without keys, so they are read as data only."""
from __future__ import annotations

import math
import re
import shutil
import statistics
from difflib import SequenceMatcher
from pathlib import Path

import numpy as np
import soundfile as sf

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
        "eighteen nineteen").split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()
MATCH = 0.92


class NoTake(Exception):
    pass


def number(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10 - 2] + (ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return ONES[n // 100] + "hundred" + (number(n % 100) if n % 100 else "")
    if n < 1000000:
        return number(n // 1000) + "thousand" + (number(n % 1000) if n % 1000 else "")
    return str(n)


def norm(s):
    """Letters only, numbers as words, so '72' heard for 'seventy-two' still matches."""
    s = re.sub(r"(?<=\d),(?=\d{3})", "", s.lower().replace("%", " percent"))
    s = re.sub(r"(\d+)\.(\d+)", lambda m: m[1] + " point " + " ".join(m[2]), s)
    s = re.sub(r"\d+", lambda m: number(int(m[0])) if len(m[0]) < 7 else m[0], s).replace("hundred and ", "hundred ")
    return re.sub(r"[^a-z0-9]", "", s)


def trimmed(x, sr, thr=-42):
    """Seconds between the first and last sound, the way the timeline trims."""
    f = int(0.02 * sr)
    n = len(x) // f
    if n < 5:
        return 0.0
    rms = np.sqrt((x[:n * f].reshape(n, f) ** 2).mean(1) + 1e-12)
    on = np.where(20 * np.log10(rms / (np.abs(x).max() + 1e-9)) > thr)[0]
    return float((on[-1] - on[0] + 3) * f / sr) if len(on) else 0.0


def pitch(x, sr):
    fr, hop = int(.04 * sr), int(.02 * sr)
    vals, peak = [], np.abs(x).max() + 1e-9
    for a in range(0, len(x) - fr, hop):
        s = x[a:a + fr] - x[a:a + fr].mean()
        if np.sqrt((s ** 2).mean()) < .05 * peak:
            continue
        ac = np.correlate(s, s, "full")[fr - 1:]
        lo, hi = int(sr / 400), int(sr / 70)
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > .3 * ac[0]:
            vals.append(sr / k)
    return float(np.median(vals)) if vals else 0.0


def read(p):
    if Path(p).stat().st_size > 20 << 20:
        raise NoTake("a take is too large")
    x, sr = sf.read(str(p), dtype="float32")
    x = x if x.ndim == 1 else x.mean(1)
    if not 8000 <= sr <= 96000 or not 0.2 < len(x) / sr < 30 or not np.isfinite(x).all() or np.abs(x).max() < 0.01:
        raise NoTake("a take is broken")
    return x, sr


def choose(folder, lines, refs, listen, reveal_start, out):
    """folder/<id>.cand<k>.wav; refs: {who: reference wav}; listen(path) returns what Whisper heard.
    Writes out/<id>.wav. Returns {id: details}. Raises NoTake naming every line without a passing take."""
    folder, out = Path(folder), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    f0 = {w: pitch(*read(p)) for w, p in refs.items()}
    picks, bad, spare = {}, [], {}
    for ln in lines:
        rows = []
        for c in sorted(folder.glob(f"{ln['id']}.cand*.wav")):
            try:
                x, sr = read(c)
            except (NoTake, RuntimeError):
                continue
            rows.append({"take": c.name, "s": round(trimmed(x, sr), 2), "f0": pitch(x, sr)})
        letters = len(norm(ln["text"]))
        mid = statistics.median([r["s"] for r in rows]) if rows else 0
        for r in rows:
            r["heard"] = listen(folder / r["take"]).strip()
            r["match"] = round(SequenceMatcher(None, norm(r["heard"]), norm(ln["text"]), autojunk=False).ratio(), 3)
            st = 12 * math.log2((r["f0"] + 1e-9) / (f0[ln["who"]] + 1e-9)) if r["f0"] else 99
            r["semitones"] = round(st, 1)
            rate = letters / max(r["s"], .01)          # letters a second: a run-on or swallowed take falls outside
            r["ok"] = (r["match"] >= MATCH and 4 <= rate <= 26 and r["s"] <= max(mid * 1.35, mid + .5) and abs(st) <= 9 and
                       (not ln["text"].startswith(reveal_start) or norm(r["heard"]).startswith(norm(reveal_start))))
            r["cost"] = abs(st) + max(0, abs(st) - 3) + (1 - r["match"]) * 10 + abs(r["s"] - mid) * 1.5
        good = sorted((r for r in rows if r["ok"]), key=lambda r: r["cost"])
        if not good:
            bad.append(ln["id"])
            continue
        picks[ln["id"]] = good[0]
        spare[ln["id"]] = good[1:]
    if bad:
        raise NoTake("no passing take for " + ", ".join(bad))
    # too long together: swap in shorter passing takes, the cheapest second saved first
    while sum(p["s"] for p in picks.values()) > roomy(len(lines)):
        swaps = [((t["cost"] - picks[i]["cost"]) / (picks[i]["s"] - t["s"]), i, t["take"]) for i, ts in spare.items() for t in ts
                 if t["s"] < picks[i]["s"] - .05]
        if not swaps:
            break
        _, i, take = min(swaps)
        picks[i] = next(t for t in spare[i] if t["take"] == take)
    for i, p in picks.items():
        shutil.copyfile(folder / p["take"], out / f"{i}.wav")
    return picks


def roomy(n_lines):
    """Seconds of speech that fit a film with acting pauses at a gentle speed-up."""
    return (26.9 - (0.12 + 0.12 * (n_lines - 1) + 0.5)) * 1.08


def tempo_for(seconds, n_lines, gap=0.12, end_hold=0.5, target=26.9, longest=28.7, top=1.12):
    """Speed (pitch kept) that fits the film, with room for acting pauses. Raises NoTake when even the top speed cannot."""
    fixed = 0.12 + gap * (n_lines - 1) + end_hold
    t = max(1.0, seconds / (target - fixed))
    t = min(top, math.ceil(t * 100) / 100)
    if seconds / t + fixed > longest:
        raise NoTake(f"the lines run {seconds:.1f} s, too long for the film")
    return t
