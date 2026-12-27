"""Post the finished story as an Instagram Reel (official Instagram API with Instagram Login).

  python src/story/instagram.py out_dir VIDEO_URL
Needs secret IG_ACCESS_TOKEN (long-lived token of the Instagram creator account). The video must be at a public URL,
so the workflow passes the raw GitHub link of the copy it just pushed to the "previews" branch.
"""
import json
import os
import sys
import time
from pathlib import Path

import requests

API = "https://graph.instagram.com/v21.0"
ROOT = Path(__file__).resolve().parent.parent.parent
STATE = ROOT / "stories_state.json"


def telegram(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    print(text, flush=True)
    if token and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": text[:4000]}, timeout=30)
        except requests.RequestException:
            pass


def caption(meta):
    tags = "#inthisworld #robloxanimation #roblox #animation #story #reels #storytime"
    if meta.get("part"):
        tags += f" #part{meta['part']}"
    lines = [meta["title"]]
    if meta.get("part") and meta.get("parts"):
        lines.append(f"Part {meta['part']} of {meta['parts']}" +
                     (" - next part tomorrow, follow so you don't miss it! 🔔" if meta["part"] < meta["parts"]
                      else " - the final part! Which part was your favourite?"))
    lines.append(meta.get("rule", ""))
    return "\n\n".join(x for x in lines if x) + "\n\n" + tags


def main(out, video_url):
    token = os.environ.get("IG_ACCESS_TOKEN")
    meta = json.loads((Path(out) / "meta.json").read_text())
    if not token:
        # not connected yet: send the video + ready caption to Telegram so it can be posted from the phone in 30 s
        tg, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
        if tg and chat:
            with open(Path(out) / "final.mp4", "rb") as f:
                requests.post(f"https://api.telegram.org/bot{tg}/sendVideo", timeout=300,
                              data={"chat_id": chat, "supports_streaming": "true",
                                    "caption": ("📸 For Instagram (Share → Reels, paste the caption below)")[:1000]},
                              files={"video": ("story.mp4", f, "video/mp4")})
            telegram(caption(meta))
        print("Instagram not connected yet; sent the video and caption to Telegram", flush=True)
        return
    # keep the 60-day token alive: refreshing extends it (the token text stays usable)
    try:
        r = requests.get("https://graph.instagram.com/refresh_access_token",
                         params={"grant_type": "ig_refresh_token", "access_token": token}, timeout=30)
        if r.ok and r.json().get("access_token"):
            token = r.json()["access_token"]
    except requests.RequestException:
        pass
    me = requests.get(f"{API}/me", params={"fields": "user_id,username", "access_token": token}, timeout=30)
    if not me.ok:
        telegram(f"❌ Instagram token problem: {me.text[:300]}\nAsk Claude to reconnect Instagram.")
        raise SystemExit(1)
    uid, uname = me.json()["user_id"], me.json().get("username", "")
    c = requests.post(f"{API}/{uid}/media", data={"media_type": "REELS", "video_url": video_url,
                                                  "caption": caption(meta), "share_to_feed": "true",
                                                  "access_token": token}, timeout=60)
    if not c.ok:
        telegram(f"❌ Instagram upload failed: {c.text[:300]}")
        raise SystemExit(1)
    cid = c.json()["id"]
    for _ in range(40):  # Instagram processes the video; usually 30-90 s
        time.sleep(10)
        st = requests.get(f"{API}/{cid}", params={"fields": "status_code,status", "access_token": token},
                          timeout=30).json()
        if st.get("status_code") == "FINISHED":
            break
        if st.get("status_code") in ("ERROR", "EXPIRED"):
            telegram(f"❌ Instagram couldn't process the video: {st.get('status', '')[:300]}")
            raise SystemExit(1)
    else:
        telegram("❌ Instagram took too long to process the video; it will try again next run.")
        raise SystemExit(1)
    p = requests.post(f"{API}/{uid}/media_publish", data={"creation_id": cid, "access_token": token}, timeout=60)
    if not p.ok:
        telegram(f"❌ Instagram publish failed: {p.text[:300]}")
        raise SystemExit(1)
    mid = p.json()["id"]
    link = ""
    try:
        link = requests.get(f"{API}/{mid}", params={"fields": "permalink", "access_token": token},
                            timeout=30).json().get("permalink", "")
    except requests.RequestException:
        pass
    try:  # remember it next to the YouTube entry
        s = json.loads(STATE.read_text())
        if s.get("stories") and s["stories"][-1].get("title") == meta["title"]:
            s["stories"][-1]["instagram"] = link or mid
            STATE.write_text(json.dumps(s, indent=2, ensure_ascii=False))
    except (OSError, ValueError):
        pass
    telegram(f"📸 Also live on Instagram (@{uname})!\n{meta['title']}\n{link}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
