"""ClipBot agent: weekly self-review.

Looks at how every posted Short performed, asks Gemini to decide a new strategy, applies it
(strategy.json + queue order), refills the queue when it runs low, and reports to Telegram.
Campaign rules in config.json (hashtags, creator names, sources) are never changed by the agent.
"""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

from gem import call_gemini

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
QUEUE = ROOT / "queue.json"
STATE = ROOT / "state.json"
STRATEGY = ROOT / "strategy.json"
MIN_VIDEOS = 6


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def telegram(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    print(text)
    if token and chat:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text, "disable_web_page_preview": True}, timeout=30)


def youtube():
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def fetch_stats(yt, posted):
    stats = {}
    ids = [p["video_id"] for p in posted]
    for i in range(0, len(ids), 50):
        res = yt.videos().list(part="statistics", id=",".join(ids[i:i + 50])).execute()
        for it in res.get("items", []):
            s = it["statistics"]
            stats[it["id"]] = {k: int(s.get(k, 0)) for k in ("viewCount", "likeCount", "commentCount")}
    return stats


def gemini_model(key):
    """Pick the newest stable Gemini Flash model this key can use (model names get retired)."""
    import re
    try:
        r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200",
                         timeout=30)
        r.raise_for_status()
        names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
        skip = ("lite", "image", "tts", "live", "audio", "embed", "exp", "preview", "8b", "learnlm",
                "robotics", "computer", "nano", "gemma")

        def score(n):
            v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
            return (not any(s in n for s in skip), "flash" in n, float(v.group(1)) if v else 0, -len(n))
        cands = [n for n in names if n.startswith("gemini")]
        if cands:
            best = max(cands, key=score)
            print("Using Gemini model:", best)
            return best
    except Exception as e:
        print("Could not list Gemini models:", e)
    return CFG["gemini_model"]


def ask_gemini(prompt):
    return json.loads(call_gemini(os.environ["GEMINI_API_KEY"], prompt, 0.4))


def clamp(v, lo, hi, default):
    try:
        return max(lo, min(hi, int(v)))
    except (TypeError, ValueError):
        return default


def main():
    queue = load(QUEUE, [])
    state = load(STATE, {"posted": []})
    strategy = load(STRATEGY, {})
    by_file = {c["file"]: c for c in queue}
    posted = state["posted"]
    now = datetime.now(timezone.utc)

    # 1. Measure
    rows = []
    if posted:
        stats = fetch_stats(youtube(), posted)
        for p in posted:
            age_h = (now - datetime.fromisoformat(p["publish_at"])).total_seconds() / 3600
            if age_h < 24 or p["video_id"] not in stats:
                continue
            c = by_file.get(p["file"], {})
            s = stats[p["video_id"]]
            rows.append({"title": c.get("title"), "hook": c.get("hook"), "source": c.get("source"),
                         "seconds": c.get("duration") or round(c.get("vod_end", 0) - c.get("vod_start", 0)),
                         "slot": p["slot"], "hours_live": round(age_h), "views": s["viewCount"],
                         "likes": s["likeCount"], "comments": s["commentCount"]})

    todo = [c for c in queue if c["file"] not in {p["file"] for p in state["posted"]}]

    # 2. Decide (weekly, and only with enough evidence)
    changes = []
    last = strategy.get("last_review")
    review_due = os.environ.get("FORCE_REVIEW") == "true" or not last or \
        (now - datetime.fromisoformat(last)).days >= 6
    reasoning = ""
    if not review_due:
        pass
    elif len(rows) >= MIN_VIDEOS:
        prompt = f"""You are the strategy brain of a YouTube Shorts clipping channel (Fortnite: SypherPK, Replays, Maddynf).
Goal: maximise views per Short (campaign pays per view, payout starts at 10,000 views).
Current strategy: {json.dumps(strategy) or "none yet (defaults)"}
Default clip length: {CFG['clip_min_sec']}-{CFG['clip_max_sec']} seconds.

Performance of posted Shorts (views after hours_live):
{json.dumps(rows, indent=1)}

Unposted clips waiting in the queue:
{json.dumps([{"file": c["file"], "title": c.get("title"), "hook": c.get("hook"), "source": c.get("source")} for c in todo])}

Find patterns (length, POV/source, hook style, title style, moment type). Decide a new strategy.
Hard rules you must keep: English only, titles name Sypher/Replays/Maddynf, positive tone, real stream footage only.
Return ONLY JSON:
{{"clip_min_sec": int 15-50, "clip_max_sec": int 25-60,
 "moment_guidance": "what kinds of moments to pick next time (1-2 sentences)",
 "title_guidance": "how to write titles (1 sentence)",
 "hook_guidance": "how to write the on-screen hook (1 sentence)",
 "queue_order": ["file names of unposted clips, best first"],
 "reasoning": "2-3 short sentences on what the data shows",
 "changes_summary": "1-2 sentences: what you changed"}}"""
        try:
            d = ask_gemini(prompt)
            lo = clamp(d.get("clip_min_sec"), 15, 50, CFG["clip_min_sec"])
            hi = clamp(d.get("clip_max_sec"), 25, 60, CFG["clip_max_sec"])
            if hi - lo < 10:
                hi = min(60, lo + 10)
            strategy = {
                **{k: strategy[k] for k in ("last_refill", "vods_exhausted") if k in strategy},
                "clip_min_sec": lo, "clip_max_sec": hi,
                "moment_guidance": str(d.get("moment_guidance", ""))[:400],
                "title_guidance": str(d.get("title_guidance", ""))[:300],
                "hook_guidance": str(d.get("hook_guidance", ""))[:300],
                "updated": now.isoformat(), "based_on_videos": len(rows),
            }
            STRATEGY.write_text(json.dumps(strategy, indent=2))
            order = [f for f in d.get("queue_order", []) if f in {c["file"] for c in todo}]
            if order:
                rest = [c for c in todo if c["file"] not in order]
                ranked = [by_file[f] for f in order] + rest
                done = [c for c in queue if c not in todo]
                QUEUE.write_text(json.dumps(done + ranked, indent=2))
                todo = ranked
                changes.append("re-ranked the queue")
            changes.insert(0, d.get("changes_summary", "updated strategy"))
            reasoning = d.get("reasoning", "")
        except Exception as e:
            reasoning = f"Strategy update failed ({e}); keeping the current strategy."
    else:
        reasoning = f"Only {len(rows)} Shorts have 24h+ of data; need {MIN_VIDEOS} before changing strategy."

    if review_due:
        strategy["last_review"] = now.isoformat()
        STRATEGY.write_text(json.dumps(strategy, indent=2))

    # 3. Refill (checked daily)
    busy = subprocess.run(["gh", "run", "list", "--workflow", "prepare.yml", "--json", "status",
                           "--jq", '[.[] | select(.status != "completed")] | length'],
                          capture_output=True, text=True).stdout.strip()
    refill = strategy.get("last_refill")
    if len(todo) <= CFG["low_queue_warning"] and busy in ("", "0") and not strategy.get("vods_exhausted"):
        if refill and (now - datetime.fromisoformat(refill["time"])).days < 2:
            pass  # a refill started recently; give it time to finish
        elif refill and len(queue) <= refill["queue_total"]:
            strategy["vods_exhausted"] = True  # last re-clip added nothing new
            changes.append("these VODs have no fresh moments left — send Claude a new campaign to keep posting")
        else:
            try:
                subprocess.run(["gh", "workflow", "run", "prepare.yml"], check=True)
                strategy["last_refill"] = {"time": now.isoformat(), "queue_total": len(queue)}
                changes.append(f"queue low ({len(todo)} left) — started re-clipping the VODs with the new strategy")
            except subprocess.CalledProcessError as e:
                changes.append(f"queue low but re-clip failed to start: {e}")
        STRATEGY.write_text(json.dumps(strategy, indent=2))

    # 3b. Self-heal: generic fallback titles (Gemini was down while clipping) -> run "Fix titles"
    generic = [c for c in todo if "went CRAZY here" in c.get("title", "")]
    if generic:
        busy_rt = subprocess.run(["gh", "run", "list", "--workflow", "retitle.yml", "--json", "status",
                                  "--jq", '[.[] | select(.status != "completed")] | length'],
                                 capture_output=True, text=True).stdout.strip()
        if busy_rt in ("", "0"):
            r = subprocess.run(["gh", "workflow", "run", "retitle.yml"], capture_output=True, text=True)
            if r.returncode == 0:
                changes.append(f"{len(generic)} clips had placeholder titles — started Fix titles")
            else:
                print("could not start Fix titles:", r.stderr)

    # 4. Report (weekly review, or whenever something changed)
    if not review_due and not changes:
        print("Nothing to do today.")
        return
    best = sorted(rows, key=lambda r: r["views"], reverse=True)[:3]
    text = "🧠 ClipBot weekly review\n" if review_due else "🧠 ClipBot update\n"
    if best:
        text += "Top Shorts: " + "; ".join(f"{r['title']} ({r['views']} views)" for r in best) + "\n"
    if reasoning:
        text += f"\nWhat the data says: {reasoning}"
    if changes:
        text += "\nWhat I changed: " + "; ".join(changes)
    if strategy.get("clip_min_sec"):
        text += f"\nClip length now {strategy.get('clip_min_sec')}-{strategy.get('clip_max_sec')}s."
    text += f"\nQueue: {len(todo)} clips left."
    telegram(text)


if __name__ == "__main__":
    main()
