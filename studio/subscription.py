"""Tells a confirmed subscription usage limit from every other error, and calls the private backup worker."""
import json
import os
import re
import sys
from pathlib import Path

# Only explicit usage-limit wording is a subscription quota: "You've hit your ... limit", "usage limit reached",
# "weekly/session/subscription/5-hour limit reached", "limit <dot> resets ...". A plain `rate_limit`, "hit your rate
# limit", an HTTP 429, "context limit reached" or a timeout is NOT quota.
LIMIT = re.compile(r"hit your (?!(?:[\w -]*\b)?rate )(?:[\w -]{0,35})limit\b|usage limit (?:hit|reached|exceeded)|"
                   r"(?:weekly|session|subscription|\d+-hour) limit (?:reached|hit|exceeded)|"
                   r"limit [\u00b7\u2022\u2219] resets", re.I)


def final_result(lines):
    last = {}
    for line in lines:
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if isinstance(event, dict) and event.get("type") == "result":
            last = event
    return last


def classify(lines, rc):
    last = final_result(lines)
    if not last.get("is_error"):
        return 0 if last and rc == 0 else 1
    msg = str(last.get("result", "")) + " " + str(last.get("errors", ""))
    if LIMIT.search(msg):
        return 75
    return 1


def call(prompt, images=(), search=False):
    if not os.environ.get("SUBSCRIPTION_DISPATCH_TOKEN"):
        raise RuntimeError("Private subscription dispatch not configured")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from private_relay import ask
    result = ask(prompt, images=images, search=search, timeout=360)
    if not isinstance(result, str) or not result.strip():
        raise RuntimeError("Private worker did not return usable output")
    return result.strip()
