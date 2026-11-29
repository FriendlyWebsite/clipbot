"""Posts one Short LIVE at a planned slot, then pings Telegram and calls the user.

cron-job.org starts this ~25 min before every possible slot. The brain plans which 2 slots to use
each day (best-so-far + one to test); this script waits for the exact minute and posts.
"""
import json
import os
import re
import subprocess
import time
from datetime import datetime, timedelta, timezone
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
    return json.loads(path.read_text()) if path.exists() else default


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


def upload(yt, clip):
    tags_line = " ".join(CFG["required_hashtags"])
    title = f"{clip['title']} {tags_line}"
    if len(title) > 100:
        title = clip["title"][:100]
    desc = (f"{clip['title']}\n\n{CFG['creators_line']} playing Fortnite together.\n\n"
            + " ".join(CFG["required_hashtags"] + CFG["extra_hashtags"]))
    body = {
        "snippet": {"title": title, "description": desc, "tags": CFG["tags"], "categoryId": "20",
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


def main():
    queue = load(QUEUE, [])
    state = load(STATE, {"posted": []})
    strategy = load(STRATEGY, {})
    test_run = os.environ.get("TEST_RUN") == "true"
    now = datetime.now(timezone.utc)
    makeup_for = None

    if not test_run:
        pause = strategy.get("pause_until")
        if pause and now < datetime.fromisoformat(pause):
            print(f"Posting paused by the agent until {pause}: {strategy.get('pause_reason', '')}")
            return
        found = find_slot(now)
        if not found:
            print("No slot near this time; nothing to do.")
            return
        slot, _, when = found
        day = when.date().isoformat()
        plan = state.get("plan", {})
        if plan.get("date") != day:
            slots = brain.plan_slots(state["posted"], ARMS, strategy, CFG["fixed_slot"],
                                     CFG.get("posts_per_day", 2))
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
            if missed and len(done_today) < CFG.get("posts_per_day", 2):
                print(f"Planned slot {missed[0]} was missed; making it up at {slot}.")
                makeup_for = missed[0]
            else:
                print(f"{slot} is not one of today's slots {plan['slots']}; skipping.")
                return
        if any(p["slot"] == slot for p in done_today):
            print(f"{slot} already posted today.")
            return
        if len(done_today) >= CFG.get("posts_per_day", 2):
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

    yt = youtube()
    try:
        brain.refresh_stats(yt, state["posted"], now)
    except Exception as e:
        print("stats refresh failed:", e)

    bad = set(state.get("bad_clips", []))
    todo = [c for c in todo if c["file"] not in bad] or todo
    DL.mkdir(exist_ok=True)
    clip = None
    for cand in todo[:5]:
        r = subprocess.run(["gh", "release", "download", "clips", "-p", cand["file"], "-D", str(DL), "--clobber"])
        if r.returncode == 0 and (DL / cand["file"]).exists() and (DL / cand["file"]).stat().st_size > 100_000:
            clip = cand
            break
        print(f"could not download {cand['file']}; skipping it", flush=True)
        state.setdefault("bad_clips", []).append(cand["file"])
        STATE.write_text(json.dumps(state, indent=2))
    if clip is None:
        telegram("⚠️ ClipBot couldn't download any clip from GitHub. I'll try again at the next slot.")
        raise SystemExit(1)

    wait = (when - datetime.now(timezone.utc)).total_seconds()
    if wait > 0:
        print(f"Waiting {int(wait)}s until {slot} IST...", flush=True)
        time.sleep(wait)

    # The old connection goes stale during the wait, so upload on a fresh one and retry network errors.
    vid = privacy = None
    for attempt in range(4):
        try:
            vid, privacy = upload(youtube(), clip)
            break
        except Exception as e:
            print(f"upload attempt {attempt + 1} failed: {e!r}", flush=True)
            if "invalid_grant" in str(e) or "invalid_client" in str(e):
                telegram("❌ ClipBot: YouTube sign-in has expired, so I can't post.\n"
                         "This is the one thing I can't fix myself. Open Claude and say "
                         "\"YouTube token expired\" and I'll walk you through a 2-minute fix.")
                raise RuntimeError("ClipBot already alerted") from e
            if attempt == 3:
                telegram(f"❌ ClipBot couldn't upload the {slot} IST Short after 4 tries.\n"
                         f"Error: {str(e)[:300]}\nI'll make it up automatically at the next time slot today.")
                raise RuntimeError("ClipBot already alerted") from e
            time.sleep(15 * (attempt + 1))
    posted_at = datetime.now(timezone.utc)
    url = f"https://youtube.com/shorts/{vid}"
    state["posted"].append({
        "file": clip["file"], "video_id": vid, "url": url, "slot": slot,
        "post_day": posted_at.astimezone(TZ).date().isoformat(),
        "publish_at": posted_at.isoformat(), "title": clip.get("title"), "hook": clip.get("hook"),
        "source": clip.get("source"), "duration": clip.get("duration"),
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
    left = len(todo) - 1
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
