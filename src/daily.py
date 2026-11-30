"""Posts one Short LIVE at a planned slot, then pings Telegram and calls the user.

cron-job.org starts this ~25 min before every possible slot. The brain plans which 2 slots to use
each day (best-so-far + one to test); this script waits for the exact minute and posts.
"""
import json
import os
import re
import subprocess
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

import brain

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CFG["timezone"])
QUEUE = ROOT / "queue.json"
STATE = ROOT / "state.json"
STRATEGY = ROOT / "strategy.json"
DL = ROOT / "dl"
ARMS = CFG.get("slot_arms", [CFG["fixed_slot"]] + CFG["candidate_slots"])


def load(path, default):
    """Read a JSON file; if it is corrupted, fall back to the newest good version in git history."""
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text())
    except ValueError:
        print(f"{path.name} is corrupted; looking for the last good version", flush=True)
    for back in range(1, 10):
        r = subprocess.run(["git", "show", f"HEAD~{back}:{path.name}"], capture_output=True, text=True, cwd=ROOT)
        if r.returncode != 0:
            break
        try:
            data = json.loads(r.stdout)
            path.write_text(json.dumps(data, indent=2))
            return data
        except ValueError:
            continue
    return default


def youtube():
    creds = Credentials(
        None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        token_uri="https://oauth2.googleapis.com/token",
    )
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def telegram(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    print(text, flush=True)
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text, "disable_web_page_preview": True}, timeout=30)
        except requests.RequestException as e:
            print("telegram failed:", e)


def call_me(private):
    """Ring the user's Telegram via CallMeBot. Returns a short problem description, or None if OK."""
    user = CFG.get("call_username")
    if not user:
        return None
    msg = (f"ClipBot here. Your new Short for the {CFG.get('campaign_short', 'campaign')} is live. "
           + ("Set it to public in YouTube Studio, then " if private else "")
           + "submit the link from Telegram within 30 minutes.")
    try:
        r = requests.get("http://api.callmebot.com/start.php",
                         params={"user": user, "text": msg, "lang": "en-GB-Standard-B", "rpt": 2, "cc": "no"},
                         timeout=90)
    except requests.RequestException as e:
        return f"could not reach CallMeBot ({e})"
    text = re.sub(r"<script.*?</script>|<style.*?</style>", " ", r.text, flags=re.S | re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    print("call reply:", text[:500], flush=True)
    low = text.lower()
    bad = ("not authorized", "unauthorized", "not allowed", "error", "invalid", "authoriz", "/start", "denied")
    if r.status_code != 200 or any(b in low for b in bad):
        return text[:220] or f"HTTP {r.status_code}"
    return None


def posts_today(day):
    """New-channel ramp: fewer posts a day until ramp_until, then the normal number."""
    if CFG.get("ramp_until") and day < CFG["ramp_until"]:
        return CFG.get("ramp_posts_per_day", 1)
    return CFG.get("posts_per_day", 2)


def slot_time(slot, day):
    h, m = map(int, slot.split(":"))
    return datetime(day.year, day.month, day.day, h, m, tzinfo=TZ)


def find_slot(now):
    """The arm this run is for: one starting within 60 min, or one we're up to 90 min late for."""
    best = None
    today = now.astimezone(TZ).date()
    for slot in ARMS:
        for d in (today - timedelta(days=1), today, today + timedelta(days=1)):
            t = slot_time(slot, d)
            diff = (t - now).total_seconds()
            if -90 * 60 <= diff <= 60 * 60 and (best is None or abs(diff) < abs(best[1])):
                best = (slot, diff, t)
    return best


def upload_title(clip):
    title = f"{clip['title']} {' '.join(CFG['required_hashtags'])}"
    return title if len(title) <= 100 else clip["title"][:100]


def is_title_of(title, clip):
    t, ct = (title or "").strip(), clip.get("title", "").strip()
    return bool(ct) and (t == upload_title(clip) or t == ct[:100] or t.startswith(ct + " "))


def upload(yt, clip):
    desc = (f"{CFG['creators_line']} in Fortnite Creative 😂 Full stream: {CFG.get('stream_link', 'twitch.tv/sypherpk')}\n\n"
            + " ".join(CFG["required_hashtags"] + CFG["extra_hashtags"]))
    body = {
        "snippet": {"title": upload_title(clip), "description": desc, "tags": CFG["tags"], "categoryId": "20",
                    "defaultLanguage": "en", "defaultAudioLanguage": "en"},
        "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": False},
    }
    media = MediaFileUpload(str(DL / clip["file"]), mimetype="video/mp4", chunksize=-1, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"], resp.get("status", {}).get("privacyStatus", "unknown")


def recent_uploads(yt, limit=15):
    """The channel's latest uploads straight from YouTube, the source of truth."""
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    playlist = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    res = yt.playlistItems().list(part="snippet", playlistId=playlist, maxResults=limit).execute()
    out = []
    for it in res.get("items", []):
        sn = it.get("snippet", {})
        vid = sn.get("resourceId", {}).get("videoId")
        if vid:
            out.append({"title": sn.get("title", ""), "video_id": vid, "published": sn.get("publishedAt")})
    return out


def nearest_arm(local_time):
    def gap(a):
        h, m = map(int, a.split(":"))
        return abs((local_time - local_time.replace(hour=h, minute=m, second=0, microsecond=0)).total_seconds())
    return min(ARMS, key=gap)


def reconcile(yt, queue, state):
    """Record any of our Shorts that is live on YouTube but missing from state.json
    (a save that failed, or an upload whose reply got lost). Prevents re-posting the same clip."""
    try:
        ups = recent_uploads(yt)
    except Exception as e:
        print("could not check YouTube uploads:", repr(e)[:200], flush=True)
        return []
    known = {p.get("video_id") for p in state["posted"]}
    posted_files = {p["file"] for p in state["posted"]}
    found = []
    for u in reversed(ups):  # oldest first
        if u["video_id"] in known:
            continue
        clip = next((c for c in queue if c["file"] not in posted_files and is_title_of(u["title"], c)), None)
        if not clip:
            continue
        try:
            when = datetime.fromisoformat(u["published"].replace("Z", "+00:00"))
        except (AttributeError, ValueError):
            when = datetime.now(timezone.utc)
        local = when.astimezone(TZ)
        state["posted"].append({
            "file": clip["file"], "video_id": u["video_id"], "url": f"https://youtube.com/shorts/{u['video_id']}",
            "slot": nearest_arm(local), "post_day": local.date().isoformat(), "publish_at": when.isoformat(),
            "title": clip.get("title"), "hook": clip.get("hook"), "source": clip.get("source"),
            "duration": clip.get("duration"), "said": (clip.get("said") or "")[:300],
            "views": None, "views_24h": None, "recovered": True})
        posted_files.add(clip["file"])
        found.append(clip["file"])
    if found:
        print("recovered posts missing from state.json:", found, flush=True)
        STATE.write_text(json.dumps(state, indent=2))
    return found


def shingles(text):
    w = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {" ".join(w[i:i + 3]) for i in range(len(w) - 2)}


def same_moment(a, b):
    """True when two clips' transcripts overlap a lot: the same moment from another streamer's POV."""
    A, B = shingles(a), shingles(b)
    if len(A) < 10 or len(B) < 10:
        return False
    return len(A & B) / min(len(A), len(B)) >= 0.12


COMMON = {"sypher", "sypherpk", "sypherpk's", "replays", "maddynf", "maddy", "the", "a", "an", "in", "on", "of", "for",
          "to", "his", "her", "this", "that", "with", "and", "is", "it", "fortnite", "fortnitecreative", "uefn", "gets",
          "insane", "crazy", "epic", "just", "so", "was", "has", "have", "off", "up", "out", "at", "by", "s"}


def title_words(t):
    words = {w for w in re.findall(r"[a-z0-9]+", (t or "").lower().replace("-", " ")) if w not in COMMON}
    return {re.sub(r"(ing|ed|es|s)$", "", w) if len(w) > 4 else w for w in words}  # rolls/rolled -> roll


def same_topic(a, b):
    """Titles about the same kind of moment (e.g. three different 'hole in one' Shorts)."""
    A, B = title_words(a), title_words(b)
    shared = A & B
    return len(shared) >= 2 and len(shared) / max(1, min(len(A), len(B))) >= 0.6


def pick_clip(todo, queue, state, channel_titles=()):
    """Next clip in queue order, but skip ones showing a moment we already posted (from another POV, or a
    moment of the same kind already on the channel, including Shorts the owner uploaded by hand)."""
    by_file = {c["file"]: c for c in queue}
    recent = [(p.get("said") or by_file.get(p["file"], {}).get("said")) for p in state["posted"][-30:]]
    recent = [r for r in recent if r]
    titles = list(channel_titles) + [p.get("title") for p in state["posted"] if p.get("title")]
    for c in todo:
        if any(same_moment(c.get("said"), r) for r in recent):
            continue
        if any(same_topic(c.get("title"), t) for t in titles):
            print(f"skipping {c['file']}: the channel already has a Short about this kind of moment", flush=True)
            continue
        return c, [x for x in todo if x is not c]
    return todo[0], todo[1:]


def main():
    queue = [c for c in load(QUEUE, []) if isinstance(c, dict) and c.get("file")]
    for c in queue:  # never fail an upload because of a half-written queue entry
        if not isinstance(c.get("title"), str) or not c["title"].strip():
            c["title"] = f"{CFG['creators_line']} Fortnite moment"
        c["said"] = c.get("said") or ""
    state = load(STATE, {"posted": []})
    if not isinstance(state, dict):
        state = {"posted": []}
    state.setdefault("posted", [])
    strategy = load(STRATEGY, {})
    if not isinstance(strategy, dict):
        strategy = {}
    test_run = os.environ.get("TEST_RUN") == "true"
    now = datetime.now(timezone.utc)
    makeup_for = None

    yt = youtube()
    reconcile(yt, queue, state)

    if not test_run:
        try:
            pause = datetime.fromisoformat(strategy.get("pause_until") or "2000-01-01T00:00:00+00:00")
        except (TypeError, ValueError):
            pause = None
        if pause and now < pause:
            print(f"Posting paused by the agent until {pause.isoformat()}: {strategy.get('pause_reason', '')}")
            return
        found = find_slot(now)
        if not found:
            print("No slot near this time; nothing to do.")
            return
        slot, _, when = found
        day = when.date().isoformat()
        plan = state.get("plan", {})
        if plan.get("date") != day:
            per_day = posts_today(day)
            slots = brain.plan_slots(state["posted"], ARMS, strategy, CFG["fixed_slot"], max(2, per_day))
            if per_day < len(slots):  # 1 a day: alternate the best time and a time still being tested
                slots = [slots[date.fromisoformat(day).toordinal() % 2]] if per_day == 1 else slots[:per_day]
            plan = {"date": day, "slots": slots, "created": now.isoformat()}
            state["plan"] = plan
            state.setdefault("plan_history", []).append(plan)
            state["plan_history"] = state["plan_history"][-30:]
            STATE.write_text(json.dumps(state, indent=2))
            print(f"Plan for {day}: {slots}")
        done_today = [p for p in state["posted"] if p.get("post_day") == day and p.get("slot") != "test"]
        if slot not in plan["slots"]:
            # Self-heal: if an earlier planned slot today failed, post in this slot instead.
            missed = [s for s in plan["slots"] if slot_time(s, when.date()) + timedelta(minutes=15) < now
                      and not any(s in (p["slot"], p.get("makeup_for")) for p in done_today)]
            if missed and len(done_today) < posts_today(day):
                print(f"Planned slot {missed[0]} was missed; making it up at {slot}.")
                makeup_for = missed[0]
            else:
                print(f"{slot} is not one of today's slots {plan['slots']}; skipping.")
                return
        if any(p["slot"] == slot for p in done_today):
            print(f"{slot} already posted today.")
            return
        if len(done_today) >= posts_today(day):
            print("Daily limit reached.")
            return
    else:
        slot, when = "test", now

    posted_files = {p["file"] for p in state["posted"]}
    skipped = set(strategy.get("skipped", []))
    todo = [c for c in queue if c["file"] not in posted_files and c["file"] not in skipped] or \
           [c for c in queue if c["file"] not in posted_files]
    if not todo:
        telegram("⚠️ ClipBot: the clip queue is empty. Send Claude a new campaign to clip.")
        return

    try:
        brain.refresh_stats(yt, state["posted"], now)
    except Exception as e:
        print("stats refresh failed:", e)

    try:
        channel_titles = [u["title"] for u in recent_uploads(yt, 50)]
    except Exception as e:
        print("could not read channel titles:", repr(e)[:200], flush=True)
        channel_titles = []
    bad = set(state.get("bad_clips", []))
    todo = [c for c in todo if c["file"] not in bad] or todo
    DL.mkdir(exist_ok=True)
    clip = None
    while todo and clip is None:
        cand, todo = pick_clip(todo, queue, state, channel_titles)
        r = subprocess.run(["gh", "release", "download", "clips", "-p", cand["file"], "-D", str(DL), "--clobber"])
        if r.returncode == 0 and (DL / cand["file"]).exists() and (DL / cand["file"]).stat().st_size > 100_000:
            clip = cand
            break
        print(f"could not download {cand['file']}; skipping it", flush=True)
        state.setdefault("bad_clips", []).append(cand["file"])
        STATE.write_text(json.dumps(state, indent=2))
        if len(state["bad_clips"]) > 40:
            break
    if clip is None:
        telegram("⚠️ ClipBot couldn't download any clip from GitHub. I'll try again at the next slot.")
        raise SystemExit(1)

    wait = (when - datetime.now(timezone.utc)).total_seconds()
    if wait > 0:
        print(f"Waiting {int(wait)}s until {slot} IST...", flush=True)
        time.sleep(wait)

    # Upload on a fresh connection (the old one goes stale during the wait). Before any retry, ask YouTube
    # whether the upload actually went through, so a lost reply never causes a duplicate post.
    known_ids = {p.get("video_id") for p in state["posted"]}
    vid = privacy = None
    for attempt in range(4):
        try:
            vid, privacy = upload(youtube(), clip)
            break
        except Exception as e:
            msg = str(e)
            print(f"upload attempt {attempt + 1} failed: {e!r}"[:500], flush=True)
            if "invalid_grant" in msg or "invalid_client" in msg:
                telegram("❌ ClipBot: YouTube sign-in has expired, so I can't post.\n"
                         "This is the one thing I can't fix myself. Open Claude and say "
                         "\"YouTube token expired\" and I'll walk you through a 2-minute fix.")
                raise RuntimeError("ClipBot already alerted") from e
            if any(k in msg for k in ("quotaExceeded", "uploadLimitExceeded", "dailyLimitExceeded")):
                telegram("❌ ClipBot: YouTube's daily upload limit was hit, so this Short wasn't posted.\n"
                         "Limits reset at 1:30 PM IST; I'll post at the next time slot after that.")
                raise RuntimeError("ClipBot already alerted") from e
            time.sleep(20)
            try:
                y = youtube()
                hit = next((u for u in recent_uploads(y) if u["video_id"] not in known_ids
                            and is_title_of(u["title"], clip)), None)
                if hit:
                    vid = hit["video_id"]
                    items = y.videos().list(part="status", id=vid).execute().get("items", [])
                    privacy = items[0]["status"]["privacyStatus"] if items else "public"
                    print(f"upload had actually gone through: {vid}", flush=True)
                    break
            except Exception as e2:
                print("could not double-check YouTube:", repr(e2)[:200], flush=True)
            if attempt == 3:
                telegram(f"❌ ClipBot couldn't upload the {slot} IST Short after 4 tries.\n"
                         f"Error: {msg[:300]}\nI'll make it up automatically at the next time slot today.")
                raise RuntimeError("ClipBot already alerted") from e
            time.sleep(15 * (attempt + 1))
    posted_at = datetime.now(timezone.utc)
    url = f"https://youtube.com/shorts/{vid}"
    state["posted"].append({
        "file": clip["file"], "video_id": vid, "url": url, "slot": slot,
        "post_day": posted_at.astimezone(TZ).date().isoformat(),
        "publish_at": posted_at.isoformat(), "title": clip.get("title"), "hook": clip.get("hook"),
        "source": clip.get("source"), "duration": clip.get("duration"), "said": (clip.get("said") or "")[:300],
        "views": None, "views_24h": None, "makeup_for": makeup_for,
    })
    STATE.write_text(json.dumps(state, indent=2))

    deadline = (posted_at + timedelta(minutes=30)).astimezone(TZ).strftime("%I:%M %p")
    text = f"🔴 LIVE NOW — {CFG.get('campaign_short', 'campaign')}\n{clip['title']}\n{url}\n\n"
    if privacy != "public":
        text += ("YouTube kept it PRIVATE.\n1) YouTube Studio → set it to Public\n2) ")
    else:
        text += "👉 "
    text += f"Submit the link on Content Rewards before {deadline} IST:\n{CFG.get('submit_url', '')}"
    left = len(todo)
    if left <= CFG["low_queue_warning"]:
        text += f"\n⚠️ Only {left} clips left in the queue."
    problem = call_me(privacy != "public")
    if problem:
        text += f"\n\n📞 The call didn't go through: {problem}"
    telegram(text)


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except Exception as e:
        import traceback
        traceback.print_exc()
        if "ClipBot" not in str(e):
            telegram(f"⚠️ ClipBot hit an error: {str(e)[:300]}\nIf a post was missed, "
                     "I'll make it up at the next time slot today.")
        raise
