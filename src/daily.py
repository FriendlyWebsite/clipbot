"""Posts one Short LIVE (public, not scheduled) at a slot time, then pings Telegram.

GitHub starts this job ~25 min before each slot; it waits until the exact minute, uploads, and alerts you
so you can submit the link to the campaign within 30 minutes.
Slots: 07:30 IST every day + one second slot per day (tests 03:30 vs 22:30, then keeps the winner).
"""
import json
import os
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
TZ = ZoneInfo(CFG["timezone"])
QUEUE = ROOT / "queue.json"
STATE = ROOT / "state.json"
DL = ROOT / "dl"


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
    print(text)
    if token and chat:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text, "disable_web_page_preview": True}, timeout=30)


def call_me(private):
    """Ring the user's Telegram via CallMeBot (free; user must /start @CallMeBot_txtbot once)."""
    user = CFG.get("call_username")
    if not user:
        return
    msg = (f"ClipBot here. Your new Short for the {CFG.get('campaign_short', 'campaign')} is live. "
           + ("Set it to public in YouTube Studio, then " if private else "")
           + "submit the link from Telegram within 30 minutes.")
    try:
        r = requests.get("http://api.callmebot.com/start.php",
                         params={"user": user, "text": msg, "lang": "en-GB-Standard-B", "rpt": 2, "cc": "no"},
                         timeout=90)
        print("call:", r.status_code, r.text[:200])
    except Exception as e:
        print("call failed:", e)


def save(state):
    STATE.write_text(json.dumps(state, indent=2))


# ------------------------------------------------------------ slot learning
def update_views(yt, state):
    now = datetime.now(timezone.utc)
    due = [p for p in state["posted"] if p.get("views") is None
           and now - datetime.fromisoformat(p["publish_at"]) >= timedelta(hours=CFG["eval_after_hours"])]
    for i in range(0, len(due), 50):
        batch = due[i:i + 50]
        res = yt.videos().list(part="statistics", id=",".join(p["video_id"] for p in batch)).execute()
        stats = {it["id"]: int(it["statistics"].get("viewCount", 0)) for it in res.get("items", [])}
        for p in batch:
            if p["video_id"] in stats:
                p["views"] = stats[p["video_id"]]


def pick_second_slot(state):
    if state.get("second_slot"):
        return state["second_slot"]
    cands = CFG["candidate_slots"]
    tests = {s: [p for p in state["posted"] if p["slot"] == s] for s in cands}
    measured = {s: [p["views"] for p in tests[s] if p.get("views") is not None] for s in cands}
    need = CFG["tests_per_candidate"]
    if all(len(v) >= need for v in measured.values()):
        best = max(cands, key=lambda s: sum(measured[s]) / len(measured[s]))
        state["second_slot"] = best
        telegram("📊 Time-slot test finished. Avg 48h views: "
                 + ", ".join(f"{s} IST = {sum(v) // len(v)}" for s, v in measured.items())
                 + f"\nFrom now on: {CFG['fixed_slot']} + {best} IST every day.")
        return best
    return min(cands, key=lambda s: len(tests[s]))


def find_slot(now):
    """The slot this run is for: next one within 60 min, or one we're up to 90 min late for."""
    best = None
    for s in [CFG["fixed_slot"]] + CFG["candidate_slots"]:
        h, m = map(int, s.split(":"))
        for day in (-1, 0, 1):
            t = (now.astimezone(TZ) + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            diff = (t - now).total_seconds()
            if -90 * 60 <= diff <= 60 * 60 and (best is None or abs(diff) < abs(best[1])):
                best = (s, diff, t)
    return best


# ------------------------------------------------------------ upload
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
    queue = json.loads(QUEUE.read_text()) if QUEUE.exists() else []
    state = json.loads(STATE.read_text()) if STATE.exists() else {"posted": [], "second_slot": None}
    test_run = os.environ.get("TEST_RUN") == "true"
    now = datetime.now(timezone.utc)

    if test_run:
        slot, slot_time = "test", now
    else:
        found = find_slot(now)
        if not found:
            print("No slot near this time; nothing to do.")
            return
        slot, _, slot_time = found
        today = slot_time.astimezone(TZ).date().isoformat()
        posted_today = [p for p in state["posted"] if p.get("ist_date") == today]
        if any(p["slot"] == slot for p in posted_today):
            print(f"{slot} already posted today.")
            return
        if slot != CFG["fixed_slot"]:
            if any(p["slot"] in CFG["candidate_slots"] for p in posted_today):
                print("Second Short already posted today.")
                return
            if slot != pick_second_slot(state):
                print(f"Today's second slot is not {slot}; skipping.")
                return

    posted_files = {p["file"] for p in state["posted"]}
    todo = [c for c in queue if c["file"] not in posted_files]
    if not todo:
        telegram("⚠️ ClipBot: the clip queue is empty. Send Claude a new campaign to clip.")
        return

    yt = youtube()
    try:
        update_views(yt, state)
    except Exception as e:
        print("view check failed:", e)

    clip = todo[0]
    DL.mkdir(exist_ok=True)
    subprocess.run(["gh", "release", "download", "clips", "-p", clip["file"], "-D", str(DL), "--clobber"],
                   check=True)  # download early so the post lands on time

    wait = (slot_time - datetime.now(timezone.utc)).total_seconds()
    if wait > 0:
        print(f"Waiting {int(wait)}s until {slot} IST...")
        time.sleep(wait)

    vid, privacy = upload(yt, clip)
    posted_at = datetime.now(timezone.utc)
    url = f"https://youtube.com/shorts/{vid}"
    state["posted"].append({"file": clip["file"], "video_id": vid, "url": url, "slot": slot,
                            "ist_date": posted_at.astimezone(TZ).date().isoformat(),
                            "publish_at": posted_at.isoformat(), "views": None})
    save(state)

    deadline = (posted_at + timedelta(minutes=30)).astimezone(TZ).strftime("%I:%M %p")
    text = f"🔴 LIVE NOW — {CFG.get('campaign_short', 'campaign')}\n{clip['title']}\n{url}\n\n"
    if privacy != "public":
        text += ("YouTube kept it PRIVATE (normal until Google approves the API audit).\n"
                 "1) YouTube Studio → set it to Public\n2) ")
    else:
        text += "👉 "
    text += f"Submit the link on Content Rewards before {deadline} IST:\n{CFG.get('submit_url', '')}"
    left = len(todo) - 1
    if left <= CFG["low_queue_warning"]:
        text += f"\n⚠️ Only {left} clips left in the queue."
    telegram(text)
    call_me(privacy != "public")


if __name__ == "__main__":
    main()
