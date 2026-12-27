"""Upload the long episode (16:9) to the story channel and link it from the bonus Shorts.

  python src/story/post_long.py out_dir
Reads out_dir/episode.mp4, episode.json, thumb.jpg. Saves episodes_state.json.
"""
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from post import telegram, youtube  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent.parent
EPS = ROOT / "episodes_state.json"


def main(out):
    out = Path(out)
    ep = json.loads((out / "episode.json").read_text())
    yt = youtube()
    if yt is None:
        telegram("🎬 Long episode is ready but the story channel isn't connected.\n" + ep["title"])
        return
    from googleapiclient.http import MediaFileUpload
    body = {"snippet": {"title": ep["title"], "description": ep["description"], "tags": ep["tags"][:30],
                        "categoryId": "1", "defaultLanguage": "en", "defaultAudioLanguage": "en"},
            "status": {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": False}}
    vid = None
    for attempt in range(4):
        try:
            media = MediaFileUpload(str(out / "episode.mp4"), mimetype="video/mp4", chunksize=16 * 1024 * 1024,
                                    resumable=True)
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
                telegram(f"❌ Long episode upload failed: {msg[:200]}")
                raise
            time.sleep(30 * (attempt + 1))
    if not vid:
        telegram("❌ Long episode upload failed 4 times.")
        raise SystemExit(1)
    url = f"https://youtu.be/{vid}"
    try:  # custom thumbnails need a phone-verified channel; skip quietly if not allowed yet
        yt.thumbnails().set(videoId=vid, media_body=MediaFileUpload(str(out / "thumb.jpg"),
                                                                     mimetype="image/jpeg")).execute()
    except Exception as e:
        print("thumbnail not set (verify the channel by phone to allow it):", str(e)[:200], flush=True)
    for b in ep.get("bonus", []):  # point the bonus Shorts to the full episode
        for sid in b.get("ids", []):
            if not sid:
                continue
            try:
                v = yt.videos().list(part="snippet", id=sid).execute()["items"][0]["snippet"]
                if url not in v.get("description", ""):
                    v["description"] = f"🎬 Watch ALL parts + a bonus story in one video: {url}\n\n" + v.get("description", "")
                    yt.videos().update(part="snippet", body={"id": sid, "snippet": {
                        k: v[k] for k in ("title", "description", "tags", "categoryId") if k in v}}).execute()
            except Exception as e:
                print("couldn't link a Short:", str(e)[:200], flush=True)
    try:
        st = json.loads(EPS.read_text())
    except (OSError, ValueError):
        st = {"episodes": [], "used_series": []}
    st["episodes"].append({"title": ep["title"], "video_id": vid, "url": url, "rule": ep.get("rule"),
                           "seconds": ep.get("seconds"), "bonus": [b["series"] for b in ep.get("bonus", [])],
                           "publish_at": datetime.now(timezone.utc).isoformat()})
    st["used_series"] = sorted(set(st.get("used_series", [])) | {b["series"] for b in ep.get("bonus", [])})
    EPS.write_text(json.dumps(st, indent=2, ensure_ascii=False))
    mins = int(ep.get("seconds", 0) // 60)
    telegram(f"📺 New long episode is live ({mins} min)!\n{ep['title']}\n{url}")


if __name__ == "__main__":
    main(sys.argv[1])
