"""Books one approved Short: YouTube (private with publishAt), a scheduled Facebook Reel, the draft release that social.py
posts from, the archive and the private notice. The only code that holds the posting keys. No AI.

Every platform's ID is saved to the store the moment it exists, so a rerun only does what is left. When an answer was lost,
the video is looked for by its title before anything is sent again. Slots already taken are read from the store and from
the live platforms, because a second publisher may book on the same channel.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import subprocess
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import checks as C
import store as S

GV = "v23.0"
UTC = dt.timezone.utc
AGAIN = dt.timedelta(hours=2)          # how long to look for a lost upload before one more try
UPLOADS = 2                            # YouTube uploads per Short, at most
SCOPES = ["https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.force-ssl"]
YT_STATUS = {"privacyStatus": "private", "selfDeclaredMadeForKids": False,
             # an animated cartoon is exempt from the altered-content disclosure, which is for realistic content
             "containsSyntheticMedia": False, "embeddable": True, "license": "youtube"}


class Wait(Exception):
    """Not a failure: look again later."""


def now():
    return dt.datetime.now(UTC)


def when(x):
    d = dt.datetime.fromisoformat(str(x).replace("Z", "+00:00"))
    if d.tzinfo is None:
        raise ValueError("a time without a zone")
    return d.astimezone(UTC).replace(microsecond=0)


def stamp(d):
    return d.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def next_slot(after, taken, cfg):
    """The next free slot at least the lead time away, in the channel's own zone across daylight saving."""
    z = ZoneInfo(cfg["slots"]["zone"])
    lead = dt.timedelta(hours=cfg["slots"]["lead_hours"])
    first = when(cfg["slots"].get("not_before") or stamp(after))      # earlier slots belong to the other publisher
    day = after.astimezone(z).date()
    for _ in range(120):
        for h in cfg["slots"]["hours"]:
            d = dt.datetime(day.year, day.month, day.day, h, tzinfo=z).astimezone(UTC)
            if d - after >= lead and d >= first and d not in taken:
                return d
        day += dt.timedelta(days=1)
    raise RuntimeError("no free slot in 120 days")


# ------------------------------------------------------------------ the platforms (tests swap this class)
def gh(*args, check=True):
    r = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    if check and r.returncode:
        raise RuntimeError(f"gh {args[0]} {args[1]} failed: {r.stderr.strip()[:300]}")
    return r


def release_posts():
    """[(id, slot)] from every draft release that carries a post.json."""
    repo = os.environ["GITHUB_REPOSITORY"]
    pages = json.loads(gh("api", "--paginate", "--slurp", f"repos/{repo}/releases?per_page=100").stdout or "[]")
    out = []
    for r in (r for page in pages for r in page):
        if not r.get("draft") or not str(r.get("tag_name", "")).startswith("pp-"):
            continue
        for x in r.get("assets", []):
            if x["name"] == "post.json":
                p = json.loads(gh("api", "-H", "Accept: application/octet-stream", f"repos/{repo}/releases/assets/{x['id']}").stdout)
                out.append((p["id"], when(p["at"])))
    return out


def waiting(items, t):
    """How many Shorts are approved or booked for a time still to come, here or by the other publisher."""
    ours = {s["id"] for s in items if s["step"] in ("ready", "held") or
            (s["step"] == "booked" and when(s["rec"]["at"]) > t)}
    return len(ours | {i for i, at in release_posts() if at > t})


class Platforms:
    def __init__(self):
        self._yt = None

    # YouTube
    def yt(self):
        if self._yt is None:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from googleapiclient.discovery import build
            c = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"], client_id=os.environ["YT_CLIENT_ID"],
                            client_secret=os.environ["YT_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token", scopes=SCOPES)
            for a in range(6):
                try:
                    c.refresh(Request())
                    break
                except Exception:
                    if a == 5:
                        raise
                    time.sleep(2 ** a)
            self._yt = build("youtube", "v3", credentials=c, cache_discovery=False)
        return self._yt

    def channel_name(self):
        got = self.yt().channels().list(part="snippet", mine=True).execute(num_retries=4).get("items", [])
        return got[0]["snippet"]["title"] if got else ""

    def uploads(self):
        """The channel's 100 newest uploads: [{id, title, uploaded, publish_at}]"""
        y = self.yt()
        ch = y.channels().list(part="contentDetails", mine=True).execute(num_retries=4)["items"][0]
        pl, ids, tok = ch["contentDetails"]["relatedPlaylists"]["uploads"], [], None
        for _ in range(2):
            r = y.playlistItems().list(part="contentDetails", playlistId=pl, maxResults=50, pageToken=tok).execute(num_retries=4)
            ids += [i["contentDetails"]["videoId"] for i in r.get("items", [])]
            tok = r.get("nextPageToken")
            if not tok:
                break
        out = []
        for i in range(0, len(ids), 50):
            r = y.videos().list(part="snippet,status", id=",".join(ids[i:i + 50]), maxResults=50).execute(num_retries=4)
            out += [{"id": v["id"], "title": v["snippet"]["title"], "uploaded": when(v["snippet"]["publishedAt"]),
                     "publish_at": when(v["status"]["publishAt"]) if v["status"].get("publishAt") else None} for v in r.get("items", [])]
        return out

    def yt_insert(self, file, copy, at, cfg):
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload
        body = {"snippet": {"title": copy["title"], "description": copy["description"], "tags": copy["tags"],
                            "categoryId": cfg["category"], "defaultLanguage": "en", "defaultAudioLanguage": "en"},
                "status": {**YT_STATUS, "publishAt": stamp(at)}}
        req = self.yt().videos().insert(part="snippet,status", body=body, media_body=MediaFileUpload(
            str(file), chunksize=64 << 20, resumable=True, mimetype="video/mp4"))
        resp, errs = None, 0
        while resp is None:
            try:
                _, resp = req.next_chunk(num_retries=6)
                errs = 0
            except HttpError as e:
                if e.resp.status not in (500, 502, 503, 504) or errs >= 8:
                    raise
                errs += 1
                time.sleep(min(60, 2 ** errs))
            except OSError:
                if errs >= 8:
                    raise
                errs += 1
                time.sleep(min(60, 2 ** errs))
        return resp["id"]

    def yt_status(self, vid):
        got = self.yt().videos().list(part="status", id=vid).execute(num_retries=4).get("items", [])
        return got[0]["status"] if got else None

    def yt_set(self, vid, at):
        self.yt().videos().update(part="status", body={"id": vid, "status": {**YT_STATUS, "publishAt": stamp(at)}}).execute(num_retries=4)

    # Facebook
    def fb(self, method, url, **kw):
        import requests
        for a in range(6):
            try:
                r = requests.request(method, url, timeout=600, **kw)
                j = r.json() if r.content else {}
            except (requests.RequestException, ValueError) as e:
                # a lost answer to a publish call is checked by the caller, never sent again here
                if a == 5 or (kw.get("data") or {} if isinstance(kw.get("data"), dict) else {}).get("upload_phase") in ("start", "finish"):
                    raise RuntimeError(f"Facebook gave no answer ({type(e).__name__})") from None
                time.sleep(min(60, 5 * 2 ** a))
                continue
            err = j.get("error") or {}
            if r.status_code < 400 and not err:
                return j
            if (err.get("is_transient") or r.status_code >= 500) and a < 5:
                time.sleep(min(60, 5 * 2 ** a))
                continue
            raise RuntimeError(f"Facebook answered {r.status_code}: {str(err.get('message', ''))[:200]}")

    def _g(self, path):
        return f"https://graph.facebook.com/{GV}/{path}"

    def _tok(self):
        return os.environ["META_PAGE_ACCESS_TOKEN"]

    def page_name(self):
        return self.fb("GET", self._g(os.environ["META_PAGE_ID"]), params={"fields": "name", "access_token": self._tok()}).get("name", "")

    def fb_scheduled(self):
        r = self.fb("GET", self._g(os.environ["META_PAGE_ID"] + "/scheduled_posts"),
                    params={"fields": "scheduled_publish_time", "limit": 100, "access_token": self._tok()})
        return [dt.datetime.fromtimestamp(int(x["scheduled_publish_time"]), UTC) for x in r.get("data", []) if x.get("scheduled_publish_time")]

    def fb_start(self):
        return self.fb("POST", self._g(os.environ["META_PAGE_ID"] + "/video_reels"), data={"upload_phase": "start", "access_token": self._tok()})["video_id"]

    def fb_upload(self, vid, file):
        b = Path(file).read_bytes()
        self.fb("POST", f"https://rupload.facebook.com/video-upload/{GV}/{vid}", data=b,
                headers={"Authorization": f"OAuth {self._tok()}", "offset": "0", "file_size": str(len(b))})

    def fb_finish(self, vid, caption, at):
        d = {"upload_phase": "finish", "video_id": vid, "description": caption, "access_token": self._tok()}
        if at - now() > dt.timedelta(minutes=20):
            d.update(video_state="SCHEDULED", scheduled_publish_time=int(at.timestamp()))
        else:       # the slot is here, for example on a resumed run: post it now
            d.update(video_state="PUBLISHED")
        self.fb("POST", self._g(os.environ["META_PAGE_ID"] + "/video_reels"), data=d)

    def fb_published(self, vid):
        """True when a finish call did go through: the Reel is scheduled, publishing or out."""
        st = self.fb("GET", self._g(vid), params={"fields": "status", "access_token": self._tok()}).get("status") or {}
        return (st.get("publishing_phase") or {}).get("status") in ("in_progress", "complete") or \
            (st.get("publishing_phase") or {}).get("publish_status") in ("scheduled", "published")

    # the draft release that social.py reads
    def release(self, tag, title, video, post):
        repo = os.environ["GITHUB_REPOSITORY"]
        if gh("release", "view", tag, "--repo", repo, check=False).returncode:
            gh("release", "create", tag, "--repo", repo, "--draft", "--title", title, "--notes", "For the cross-poster.")
        # the video first and post.json last: the cross-poster only acts once post.json is there
        gh("release", "upload", tag, "--repo", repo, "--clobber", str(video))
        gh("release", "upload", tag, "--repo", repo, "--clobber", str(post))

    def release_posts(self):
        return release_posts()


PLATFORMS = Platforms


def slots_taken(p, items, me):
    """Every slot in use. The store, YouTube and the draft releases must all answer; Facebook's list is a bonus."""
    taken = {when(s["rec"]["at"]) for s in items if s["id"] != me and (s.get("rec") or {}).get("at")}
    taken |= {v["publish_at"] for v in p.uploads() if v["publish_at"] and v["id"] != me}
    taken |= {at for i, at in p.release_posts() if i != me}
    try:
        taken |= {x.replace(microsecond=0) for x in p.fb_scheduled()}
    except Exception as e:
        print("Facebook's schedule could not be read:", type(e).__name__)
    return taken


def run(st, s, cfg, tmp, items, rehearse=False, platforms=None):
    import pipe
    ok = s.get("approved") or {}
    copy = S.get_json(st, pipe.wk(s, "copy.json"))
    C.copy_errors(copy, cfg)
    mp4, yt = tmp / "video.mp4", tmp / "youtube.mp4"
    if not st.download(pipe.wk(s, "final.mp4"), mp4) or not st.download(pipe.wk(s, "final_yt.mp4"), yt):
        raise pipe.Stop("an approved file is missing")

    def same():
        """Asked again right before each upload: the verdict is about exactly these files and words."""
        if not ok.get("subject") or pipe.subject(st, s, mp4, yt) != ok["subject"] or S.get_json(st, pipe.wk(s, "copy.json")) != copy:
            raise pipe.Stop("a film, the script or the post changed after it was approved")
    same()
    if not ok.get("honest", 0) >= C.HONEST_MIN or not (ok.get("craft", 0) >= pipe.CRAFT_PASS or ok.get("craft_override")) or \
            ok.get("result") not in ("PASS", "OVERRIDE"):
        raise pipe.Stop("this Short is not approved")
    lengths = [_seconds(f) for f in (mp4, yt)]
    if not lengths[0] <= 60 or abs(lengths[0] - lengths[1]) > 0.05:
        raise pipe.Stop("the two files differ in length")
    if rehearse:
        # no posting key exists in this job, so only the store's own bookings are known here
        at = next_slot(now(), {when(x["rec"]["at"]) for x in items if (x.get("rec") or {}).get("at")}, cfg)
        print(f"NO POST. {s['id']} would be booked for {stamp(at)} (or the next slot that is free on the platforms): "
              f"YouTube private with a publish time, a scheduled Reel, draft release pp-{s['id']}, archive, notice")
        s["rec"] = {"rehearsed": stamp(at)}
        s["step"] = "booked"
        pipe.save(st, s)
        return
    p = (platforms or PLATFORMS)()
    for name in (p.channel_name(), p.page_name()):
        if cfg["channel_match"] not in name.lower():
            raise pipe.Stop("the posting keys point at another channel or Page")
    rec = s.setdefault("rec", {})
    keep = lambda: pipe.save(st, s)
    at = when(rec["at"]) if rec.get("at") else None
    if not rec.get("yt_vid") and rec.get("yt_started"):
        lost = [v for v in p.uploads() if v["title"] == copy["title"] and v["uploaded"] >= when(rec["yt_started"]) - dt.timedelta(minutes=10)]
        if lost:
            rec["yt_vid"] = lost[0]["id"]
            if lost[0]["publish_at"]:
                rec["at"] = stamp(lost[0]["publish_at"])
                at = when(rec["at"])
            keep()
        elif now() - when(rec["yt_started"]) < AGAIN:
            raise Wait("the YouTube upload's answer was lost; looking for the video again before any second upload")
        elif rec.get("yt_tries", 1) >= UPLOADS:
            raise pipe.Stop("YouTube upload tried twice and no video was found")
    if not rec.get("yt_vid"):
        lead = dt.timedelta(hours=cfg["slots"]["lead_hours"])
        taken = slots_taken(p, items, s["id"])
        if at is None or at - now() < lead or at in taken:
            at = next_slot(now(), taken, cfg)
        rec["at"] = stamp(at)
        rec["yt_started"], rec["yt_tries"] = now().isoformat(), rec.get("yt_tries", 0) + 1
        keep()                                  # before the upload: a lost answer must be known
        same()
        rec["yt_vid"] = p.yt_insert(yt, copy, at, cfg)
        keep()
        print("YouTube: uploaded")
    if not rec.get("yt"):
        if at > now():
            # the other publisher may have taken the same slot in the meantime: then ours moves
            taken = {v["publish_at"] for v in p.uploads() if v["id"] != rec["yt_vid"] and v["publish_at"]}
            if at in taken and not rec.get("fb_session"):
                at = next_slot(now(), taken | slots_taken(p, items, rec["yt_vid"]) - {at}, cfg)
                rec["at"] = stamp(at)
                keep()
            p.yt_set(rec["yt_vid"], at)
            confirm(p, rec["yt_vid"], at)
        # a slot that has passed: the video may be public by now, so it is never set back to private
        rec["yt"] = rec["yt_vid"]
        keep()
        print("YouTube: scheduled and not made for kids")
    if not rec.get("fb"):
        f = rec.setdefault("fb_session", {})
        if not f.get("video_id"):
            f["video_id"] = p.fb_start()
            keep()
        if not f.get("uploaded"):
            same()
            p.fb_upload(f["video_id"], mp4)
            f["uploaded"] = True
            keep()
        if not (f.get("finishing") and p.fb_published(f["video_id"])):
            f["finishing"] = now().isoformat()
            keep()
            p.fb_finish(f["video_id"], copy["caption"], at)
        rec["fb"] = f["video_id"]
        keep()
        print("Facebook: scheduled")
    if not rec.get("cloud"):
        post = tmp / "post.json"
        post.write_text(json.dumps({"id": s["id"], "at": at.isoformat(), "title": copy["title"], "caption": copy["caption"],
                                    "yt": rec["yt"]}, indent=1, ensure_ascii=False), encoding="utf-8")
        same()
        p.release(f"pp-{s['id']}", s["id"], mp4, post)
        rec["cloud"] = f"pp-{s['id']}"
        keep()
        print("Release: ready for the cross-poster")
    try:
        archive(st, s, copy, rec, mp4, yt, cfg)
    except Exception as e:                      # never blocks a booking
        rec["archive_error"] = type(e).__name__
        print("the archive copy was not made:", type(e).__name__)
    s["step"] = "booked"
    pipe.log(s, f"booked for {rec['at']}")
    keep()
    z = at.astimezone(ZoneInfo(cfg["slots"]["zone"]))
    pipe.notice(f"{copy['title']} is booked for {z:%a %d %b %H:%M} ({cfg['slots']['zone']}). YouTube https://youtube.com/shorts/{rec['yt']} , "
                f"Facebook Reel {rec['fb']}. Instagram and TikTok follow within 30 minutes of the slot. Craft {ok['craft']}, "
                f"virality {ok['virality']} ({ok['result']}{', craft by the standing override' if ok.get('craft_override') else ''})." + (" The archive copy is missing." if rec.get("archive_error") else ""))


def confirm(p, vid, at, polls=12, pause=15):
    """Read back: private, the right publish time, not made for kids. The flags can take a minute to show."""
    got = None
    for i in range(polls):
        got = p.yt_status(vid)
        if got and not got.get("selfDeclaredMadeForKids") and not got.get("madeForKids") and got.get("privacyStatus") == "private" \
                and got.get("publishAt") and when(got["publishAt"]) == at:
            return
        if i < polls - 1:
            time.sleep(pause)
    raise RuntimeError("YouTube does not read back as private, scheduled and not made for kids")


def _seconds(f):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(f)],
                       capture_output=True, text=True, timeout=120)
    return float(r.stdout.strip())


def archive(st, s, copy, rec, mp4, yt, cfg):
    """Keep both finals in the channel's bucket, in the folders the other publisher uses, each with a side note."""
    import pipe
    if rec.get("archived"):
        return
    month, lines = now().strftime("%Y-%m"), []
    for kind, src, f, name in (("shorts", "final.mp4", mp4, f"{s['id']}.mp4"), ("shorts-youtube-1440", "final_yt.mp4", yt, f"{s['id']}_yt1440.mp4")):
        k = f"{kind}/{month}/{name}"
        st.copy(pipe.wk(s, src), k)
        side = {"channel": cfg["archive_channel"], "kind": kind, "key": k, "sha1": hashlib.sha1(f.read_bytes()).hexdigest(),
                "bytes": f.stat().st_size, "archived": now().isoformat(timespec="seconds"), "title": copy["title"], "id": s["id"],
                "youtube": rec["yt"], "facebook": rec["fb"], "slot": rec["at"], "review_score": s["approved"]["craft"], "source": "cloud"}
        st.put(k + ".json", json.dumps(side, indent=1, ensure_ascii=False).encode(), raw=True)
        lines.append(json.dumps(side, ensure_ascii=False))
    # its own list: the other publisher rewrites manifest.jsonl from its local copy
    old = st.get("manifest-cloud.jsonl", raw=True) or b""
    st.put("manifest-cloud.jsonl", old + ("\n".join(lines) + "\n").encode(), raw=True)
    rec["archived"] = [json.loads(x)["key"] for x in lines]
