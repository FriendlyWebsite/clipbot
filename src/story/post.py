"""Story channel: learn from past views, and post a finished story Short.

  python src/story/post.py learn          -> refresh views of past stories, write guidance for the writer
  python src/story/post.py post out_dir   -> upload out_dir/final.mp4 as a public Short, Telegram, record it
Needs secrets YT_CLIENT_ID, YT_CLIENT_SECRET, YT_STORY_REFRESH_TOKEN (the story channel), TG_BOT_TOKEN, TG_CHAT_ID.
"""
import json
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent.parent
STATE = ROOT / "stories_state.json"


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"stories": []}


def save_state(s):
    STATE.write_text(json.dumps(s, indent=2, ensure_ascii=False))


def telegram(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    print(text, flush=True)
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": False}, timeout=30)
        except requests.RequestException as e:
            print("telegram failed:", e)


def youtube():
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    tok = os.environ.get("YT_STORY_REFRESH_TOKEN")
    if not tok:
        return None
    creds = Credentials(None, refresh_token=tok, client_id=os.environ["YT_CLIENT_ID"],
                        client_secret=os.environ["YT_CLIENT_SECRET"], token_uri="https://oauth2.googleapis.com/token")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def learn():
    state = load_state()
    yt = youtube()
    now = datetime.now(timezone.utc)
    recent = [s for s in state["stories"] if s.get("video_id")
              and now - datetime.fromisoformat(s["publish_at"]) < timedelta(days=14)]
    if yt and recent:
        for i in range(0, len(recent), 50):
            batch = recent[i:i + 50]
            try:
                res = yt.videos().list(part="statistics", id=",".join(s["video_id"] for s in batch)).execute()
            except Exception as e:
                print("stats failed:", e)
                break
            info = {it["id"]: it.get("statistics", {}) for it in res.get("items", [])}
            for s in batch:
                st = info.get(s["video_id"])
                if st is None:
                    s["missing"] = True
                    continue
                s["views"] = int(st.get("viewCount", 0) or 0)
                s["likes"] = int(st.get("likeCount", 0) or 0)
                if s.get("views_24h") is None and now - datetime.fromisoformat(s["publish_at"]) >= timedelta(hours=24):
                    s["views_24h"] = s["views"]
    measured = [s for s in state["stories"] if s.get("views_24h") is not None]
    if len(measured) >= 3:
        best = sorted(measured, key=lambda s: s["views_24h"], reverse=True)
        top, bottom = best[:3], best[-2:]
        moods = {}
        for s in measured:
            moods.setdefault(s.get("mood", "?"), []).append(math.log1p(s["views_24h"]))
        mood_rank = sorted(moods, key=lambda m: sum(moods[m]) / len(moods[m]), reverse=True)
        state["guidance"] = (
            "Best so far: " + "; ".join(f'"{s["rule"]}" ({s["views_24h"]} views in 24h)' for s in top)
            + ". Weakest: " + "; ".join(f'"{s["rule"]}" ({s["views_24h"]})' for s in bottom)
            + f". Moods ranked by views: {', '.join(mood_rank)}. Lean toward what worked, but keep every idea new.")
    save_state(state)
    print("guidance:", state.get("guidance", "(not enough data yet)"))


def post(out):
    out = Path(out)
    meta = json.loads((out / "meta.json").read_text())
    state = load_state()
    yt = youtube()
    if yt is None:
        telegram("🎬 New story video is ready, but the story YouTube channel isn't connected yet "
                 "(YT_STORY_REFRESH_TOKEN secret missing). Ask Claude to connect it.\n\n" + meta["title"])
        return
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": meta["title"], "description": meta["description"], "tags": meta["tags"],
                        "categoryId": "1", "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": False}}
    vid = None
    for attempt in range(4):
        try:
            media = MediaFileUpload(str(out / "final.mp4"), mimetype="video/mp4", chunksize=-1, resumable=True)
            req = yt.videos().insert(part="snippet,status", body=body, media_body=media)
            resp = None
            while resp is None:
                _, resp = req.next_chunk()
            vid = resp["id"]
            break
        except Exception as e:
            msg = str(e)
            print(f"upload attempt {attempt + 1} failed: {msg[:300]}", flush=True)
            if "invalid_grant" in msg or "quotaExceeded" in msg or "uploadLimitExceeded" in msg:
                telegram(f"❌ Story upload failed: {msg[:200]}")
                raise
            time.sleep(20 * (attempt + 1))
            # did it actually go through? (reply lost)
            try:
                ch = yt.channels().list(part="contentDetails", mine=True).execute()
                pl = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
                items = yt.playlistItems().list(part="snippet", playlistId=pl, maxResults=5).execute().get("items", [])
                hit = next((it for it in items if it["snippet"]["title"] == meta["title"]), None)
                if hit:
                    vid = hit["snippet"]["resourceId"]["videoId"]
                    break
            except Exception:
                pass
    if not vid:
        telegram("❌ Story video couldn't be uploaded after 4 tries; I'll try again next run.")
        raise SystemExit(1)
    now = datetime.now(timezone.utc)
    url = f"https://youtube.com/shorts/{vid}"
    state["stories"].append({"rule": meta["rule"], "title": meta["title"], "mood": meta.get("mood"),
                             "seconds": meta.get("seconds"), "video_id": vid, "url": url,
                             "publish_at": now.isoformat(), "views": None, "views_24h": None})
    save_state(state)
    telegram(f"🎬 New story is live!\n{meta['title']}\n{url}")


if __name__ == "__main__":
    if sys.argv[1] == "learn":
        learn()
    else:
        post(sys.argv[2])
