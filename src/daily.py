"""Runs once a day: learn the best second time slot, schedule today's 2 Shorts, ping Telegram."""
import json
import os
import subprocess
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


def slot_report(state):
    rep = {}
    for p in state["posted"]:
        r = rep.setdefault(p["slot"], {"tests": 0, "views": []})
        r["tests"] += 1
        if p.get("views") is not None:
            r["views"].append(p["views"])
    return rep


def pick_second_slot(state):
    if state.get("second_slot"):
        return state["second_slot"]
    rep = slot_report(state)
    need = CFG["tests_per_candidate"]
    cands = CFG["candidate_slots"]
    measured = {s: rep.get(s, {}).get("views", []) for s in cands}
    if all(len(v) >= need for v in measured.values()):
        best = max(cands, key=lambda s: sum(measured[s]) / len(measured[s]))
        state["second_slot"] = best
        telegram(f"📊 Slot test finished. Avg 48h views: "
                 + ", ".join(f"{s} IST = {sum(v)//len(v)}" for s, v in measured.items())
                 + f"\nFrom now on: 07:30 + {best} IST every day.")
        return best
    # still testing: use the candidate with the fewest tests so far
    return min(cands, key=lambda s: rep.get(s, {}).get("tests", 0))


def next_time(hhmm, after):
    h, m = map(int, hhmm.split(":"))
    t = after.astimezone(TZ).replace(hour=h, minute=m, second=0, microsecond=0)
    while t <= after + timedelta(minutes=45):
        t += timedelta(days=1)
    return t


# ------------------------------------------------------------ upload
def upload(yt, clip, publish_at):
    DL.mkdir(exist_ok=True)
    subprocess.run(["gh", "release", "download", "clips", "-p", clip["file"], "-D", str(DL), "--clobber"],
                   check=True)
    tags_line = " ".join(CFG["required_hashtags"])
    title = f"{clip['title']} {tags_line}"
    if len(title) > 100:
        title = clip["title"][:100]
    desc = (f"{clip['title']}\n\n{CFG['creators_line']} playing Fortnite together.\n\n"
            + " ".join(CFG["required_hashtags"] + CFG["extra_hashtags"]))
    body = {
        "snippet": {"title": title, "description": desc, "tags": CFG["tags"], "categoryId": "20",
                    "defaultLanguage": "en", "defaultAudioLanguage": "en"},
        "status": {"privacyStatus": "private",
                   "publishAt": publish_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                   "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False},
    }
    media = MediaFileUpload(str(DL / clip["file"]), mimetype="video/mp4", chunksize=-1, resumable=True)
    req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
    resp = None
    while resp is None:
        _, resp = req.next_chunk()
    return resp["id"]


def main():
    queue = json.loads(QUEUE.read_text()) if QUEUE.exists() else []
    state = json.loads(STATE.read_text()) if STATE.exists() else {"posted": [], "second_slot": None}
    yt = youtube()

    try:
        update_views(yt, state)
    except Exception as e:
        print("view check failed:", e)

    posted_files = {p["file"] for p in state["posted"]}
    todo = [c for c in queue if c["file"] not in posted_files]
    now = datetime.now(timezone.utc)
    slots = [CFG["fixed_slot"], pick_second_slot(state)]

    msgs = []
    for slot in slots:
        if not todo:
            break
        clip = todo.pop(0)
        when = next_time(slot, now)
        vid = upload(yt, clip, when)
        url = f"https://youtube.com/shorts/{vid}"
        state["posted"].append({"file": clip["file"], "video_id": vid, "url": url, "slot": slot,
                                "publish_at": when.astimezone(timezone.utc).isoformat(), "views": None})
        msgs.append(f"• {when.strftime('%a %d %b %I:%M %p')} IST — {clip['title']}\n  {url}")
        STATE.write_text(json.dumps(state, indent=2))  # save after each upload

    text = "🎬 Scheduled today:\n" + ("\n".join(msgs) if msgs else "nothing — queue is empty!")
    text += ("\n\nAfter each goes public, submit the link on Content Rewards (SypherPK campaign)."
             "\nIf it's still Private at that time, flip it to Public in YouTube Studio.")
    if len(todo) <= CFG["low_queue_warning"]:
        text += f"\n⚠️ Only {len(todo)} clips left in the queue."
    telegram(text)
    STATE.write_text(json.dumps(state, indent=2))


if __name__ == "__main__":
    main()
