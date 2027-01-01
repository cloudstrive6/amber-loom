"""Portable read-only video guidance. Python standard library, no credentials."""
import argparse
import concurrent.futures
import functools
import http.client
import sys
import urllib.request

# Replaced at build time with reviewed constants only.
CONFIG = {
  "start": "Optional treatments [",
  "end": "] Keep all format, safety and approval rules. ",
  "marker": "Per-video creative selection v1",
  "story": "Story check v2. Where useful, show who cares and why, invite a fair guess, then answer it with evidence, a choice or a consequence. Let the answer cause the next question or stop. In longer work give each chapter a result that advances or complicates the central question and room to absorb it. Check that available material earns the runtime. Keep warnings and direct fixes immediate. Respect locked work and the required output. ",
  "fallback": "Optional treatments [For a misconception, show a counterexample then explain why. For a mystery, plant a visible clue then revisit its meaning. For scale, establish a familiar landmark then match framing across the change. For atmosphere, follow a quiet action then hold for its effect. When motion helps a spoken reveal, land the camera reveal on the key word then hold for clarity. When an object carries the story, show it clearly on the decisive beat then check that hands and captions leave the detail visible. When the outcome raises a useful question, show the verified result first then explain only supported causes without delaying warnings.] Keep all format, safety and approval rules. ",
  "selection": "Before drafting and again at review, compare two eligible treatments for the audience, verified material, runtime and promised answer. Use only supported claims and available footage. Preserve safety, approvals and project rules. Keep planning internal and return only the required format.",
  "cases": [
    "For a misconception",
    "For a puzzle",
    "For scale",
    "For atmosphere",
    "For a mystery",
    "For real footage",
    "For a process",
    "For stakes",
    "For a reversal",
    "For instruction",
    "For pacing",
    "When motion helps a spoken reveal",
    "When an object carries the story",
    "When the outcome raises a useful question"
  ],
  "moves": [
    "show a counterexample",
    "explain why",
    "preview the result",
    "isolate the decisive step",
    "land the camera reveal on the key word",
    "hold for clarity",
    "show it clearly on the decisive beat",
    "check that hands and captions leave the detail visible",
    "show the verified result first",
    "explain only supported causes without delaying warnings",
    "establish a familiar landmark",
    "match framing across the change",
    "follow a quiet action",
    "hold for its effect",
    "plant a visible clue",
    "revisit its meaning",
    "keep the authentic response",
    "show a concrete consequence",
    "show an actual attempt",
    "demonstrate the correction",
    "use a natural sound cue",
    "leave a beat of silence",
    "close on the evidence",
    "pose one answerable question",
    "reveal the missing detail",
    "follow a continuous movement",
    "widen to show context",
    "cut to the relevant detail",
    "compare the same point before and after"
  ]
}

MIRRORS = (
    "https://raw.githubusercontent.com/cloudstrive6/doomed-doug-studio/main/shorts_a2/auto/prompts/plan.md",
    "https://raw.githubusercontent.com/cloudstrive6/informed-social-posting-automation/main/agents/flat-writer.md",
)
LIMIT = 128 * 1024


class _LocalOnlyOnRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url):
    if url not in MIRRORS:
        raise ValueError("unapproved source")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _LocalOnlyOnRedirect())
    with opener.open(url, timeout=4) as response:
        if response.status != 200 or response.geturl() != url:
            raise ValueError("source unavailable")
        return response.read(LIMIT + 1)


def _parse(raw):
    if not 0 < len(raw) <= LIMIT:
        raise ValueError("invalid size")
    text = raw.decode("utf8")
    cfg = CONFIG
    head = cfg["marker"] + ". " + cfg["start"]
    tail = cfg["end"] + cfg["story"]
    if text.count(head) != 1 or text.count(tail) != 1:
        raise ValueError("missing or duplicate guidance")
    body, found, _ = text.partition(head)[2].partition(tail)
    if not found or not body.endswith(".") or len(cfg["start"] + body + cfg["end"]) > 720:
        raise ValueError("bad boundary")
    cases = {c:c for c in cfg["cases"]}
    moves = {m:m for m in cfg["moves"]}
    rows = body[:-1].split(". ")
    if not 1 <= len(rows) <= 8 or len(set(rows)) != len(rows):
        raise ValueError("invalid option count")
    # Rebuild every word from local entries. No remote prose, URLs or code reach a prompt.
    canonical = []
    for row in rows:
        case, _, actions = row.partition(", ")
        steps = actions.split(" then ")
        if case not in cases or not 2 <= len(steps) <= 4 or len(set(steps)) != len(steps):
            raise ValueError("invalid option")
        if any(step not in moves for step in steps):
            raise ValueError("unknown move")
        canonical.append(cases[case] + ", " + " then ".join(moves[step] for step in steps))
    return cfg["start"] + ". ".join(canonical) + "." + cfg["end"]


@functools.lru_cache(maxsize=2)
def _resolve(offline):
    if not offline:
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                a, b = (_parse(raw) for raw in pool.map(_fetch, MIRRORS))
            if a == b:
                return a, "mirrors"
        except (OSError, ValueError, RuntimeError, EOFError, http.client.HTTPException):
            pass
    return CONFIG["fallback"], "bundled"


def guidance(*, offline=False):
    """Call once per writing job. Reuse this result for review and retries."""
    pack, _ = _resolve(offline)
    return CONFIG["marker"] + ". " + pack + CONFIG["story"] + CONFIG["selection"]


def enrich(template, *, offline=False):
    """Add options to an existing local story prompt. Never send the template."""
    head = CONFIG["marker"] + ". "
    if (template.count(head) != 1 or head + CONFIG["story"] not in template
            or CONFIG["start"] in template):
        return template
    pack, _ = _resolve(offline)
    return template.replace(head, head + pack, 1)


def refresh(template, *, offline=False):
    """Replace only a known local block, preserving all other prompt bytes."""
    c = CONFIG
    for sep in (". ", "\n"):
        prefix = c["marker"] + sep
        old = prefix + c["fallback"] + c["story"]
        if template.count(old) == 1 and template.count(c["marker"]) == 1:
            pack, _ = _resolve(offline)
            return template.replace(old, prefix + pack + c["story"], 1)
    return template


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--stdin", action="store_true")
    args = parser.parse_args()
    if CONFIG is None:
        parser.error("Build the portable reader before use.")
    if args.check:
        mode = _resolve(args.offline)[1]
        print(mode)
        return int(not args.offline and mode != "mirrors")
    if args.stdin:
        sys.stdout.buffer.write(refresh(sys.stdin.buffer.read().decode("utf8"), offline=args.offline).encode("utf8"))
        return 0
    print(guidance(offline=args.offline))
    return 0


if __name__ == "__main__":
    sys.exit(main())
