"""ClipBot agent: runs daily. Checks that posting works, studies how every Short did, decides what
to change, applies it within hard limits, remembers its reasoning, and reports on Telegram.

What it can change: queue order, titles of unposted clips, skip weak clips, clip length and
moment/title/hook style for future clips, preferred/avoided posting times, re-clip, short pause.
What it can never change: campaign rules (hashtags, creator names, English, real footage),
the 2-posts-a-day limit, accounts, or anything already posted.
"""
import json
import os
import re
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build

import brain
from gem import call_gemini

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
QUEUE, STATE, STRATEGY, MEMORY = (ROOT / f for f in ("queue.json", "state.json", "strategy.json",
                                                      "agent_memory.json"))
ARMS = CFG.get("slot_arms", [CFG["fixed_slot"]] + CFG["candidate_slots"])
GENERIC = "went CRAZY here"


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(path, data):
    path.write_text(json.dumps(data, indent=2))


def telegram(text):
    token, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    print(text, flush=True)
    if token and chat:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      json={"chat_id": chat, "text": text[:4000], "disable_web_page_preview": True}, timeout=30)


def youtube():
    creds = Credentials(None, refresh_token=os.environ["YT_REFRESH_TOKEN"],
                        client_id=os.environ["YT_CLIENT_ID"], client_secret=os.environ["YT_CLIENT_SECRET"],
                        token_uri="https://oauth2.googleapis.com/token")
    return build("youtube", "v3", credentials=creds, cache_discovery=False)


def gh_json(args):
    r = subprocess.run(["gh"] + args, capture_output=True, text=True)
    try:
        return json.loads(r.stdout or "[]")
    except ValueError:
        return []


def busy(workflow):
    runs = gh_json(["run", "list", "--workflow", workflow, "--limit", "5", "--json", "status"])
    return any(r.get("status") != "completed" for r in runs)


def actions_minutes_this_month(now):
    """Rough GitHub Actions minutes used this month (private repos get 2000 free). None if public/unknown."""
    try:
        vis = subprocess.run(["gh", "repo", "view", "--json", "visibility", "-q", ".visibility"],
                             capture_output=True, text=True).stdout.strip()
        if vis.upper() == "PUBLIC":
            return None
        runs = gh_json(["run", "list", "--limit", "500", "--created", f">={now.strftime('%Y-%m-01')}",
                        "--json", "workflowName,startedAt,updatedAt"])
        total = 0
        for r in runs:
            s = datetime.fromisoformat(r["startedAt"].replace("Z", "+00:00"))
            e = datetime.fromisoformat(r["updatedAt"].replace("Z", "+00:00"))
            mins = max(1, -(-int((e - s).total_seconds()) // 60))
            total += mins * (3 if "clips" in r.get("workflowName", "").lower() else 1)
        return total
    except Exception as e:
        print("could not estimate Actions minutes:", e)
        return None


# ------------------------------------------------------------------ 1. health check
def health(state, queue, todo, now):
    problems = []
    for plan in state.get("plan_history", [])[-3:]:
        for slot in (plan.get("slots") or []) if isinstance(plan, dict) else []:
            try:
                h, m = map(int, slot.split(":"))
                d = datetime.fromisoformat(plan["date"])
                t = datetime(d.year, d.month, d.day, h, m, tzinfo=timezone(timedelta(hours=5, minutes=30)))
                made = datetime.fromisoformat(plan.get("created", "2000-01-01T00:00:00+00:00"))
            except (KeyError, ValueError, TypeError, AttributeError):
                continue
            if t > made and now - t > timedelta(hours=2) and not any(
                    p.get("post_day") == plan["date"] and slot in (p.get("slot"), p.get("makeup_for"))
                    for p in state["posted"]):
                problems.append(f"missed planned slot {slot} IST on {plan['date']}")
    since = (now - timedelta(hours=26)).isoformat()
    for r in gh_json(["run", "list", "--limit", "30", "--json", "workflowName,conclusion,createdAt"]):
        if r.get("conclusion") == "failure" and r.get("createdAt", "") >= since:
            problems.append(f"workflow failed: {r['workflowName']} at {r['createdAt'][:16]}Z")
    for p in [x for x in state["posted"] if isinstance(x, dict) and x.get("slot") != "test"][-6:]:
        p.setdefault("url", f"https://youtube.com/shorts/{p.get('video_id')}")
        if p.get("missing"):
            problems.append(f"video {p['url']} is gone from YouTube")
        elif p.get("privacy") and p["privacy"] != "public":
            problems.append(f"video {p['url']} is {p['privacy']}")
        elif p.get("upload_status") in ("rejected", "failed"):
            problems.append(f"video {p['url']} upload {p['upload_status']}")
    if len(todo) <= CFG["low_queue_warning"]:
        problems.append(f"only {len(todo)} clips left in the queue")
    used = actions_minutes_this_month(now)
    if used is not None and used > 1500:
        problems.append(f"GitHub free minutes: about {used} of 2000 used this month; posting stops if they run out")
    generic = [c for c in todo if GENERIC in c.get("title", "")]
    if generic:
        problems.append(f"{len(generic)} queued clips still have placeholder titles")
    return problems


# ------------------------------------------------------------------ 2. apply guarded actions
def apply_actions(actions, queue, todo, strategy, n_measured, now, has_problems=False):
    done, refused = [], []
    todo_files = {c["file"] for c in todo}
    by_file = {c["file"]: c for c in queue}
    retitles = skips = 0
    if not isinstance(strategy.get("skipped"), list):
        strategy["skipped"] = []

    def strs(v):
        return [x for x in v if isinstance(x, str)] if isinstance(v, list) else []
    for a in actions if isinstance(actions, list) else []:
        if not isinstance(a, dict):
            continue
        t = a.get("type")
        if t == "retitle":
            f, title = a.get("file"), str(a.get("title", "")).strip()
            if (isinstance(f, str) and f in todo_files and retitles < 10 and 10 <= len(title) <= 60 and "#" not in title
                    and re.search(r"sypher|replays|maddy", title, re.I)):
                by_file[f]["title"] = title
                retitles += 1
                done.append(f"retitled {f} → “{title}”")
            else:
                refused.append(f"retitle {f}")
        elif t == "reorder":
            order = list(dict.fromkeys(f for f in strs(a.get("order")) if f in todo_files))
            if order:
                first = [by_file[f] for f in order]
                rest = [c for c in queue if c["file"] in todo_files and c["file"] not in order]
                posted_part = [c for c in queue if c["file"] not in todo_files]
                queue[:] = posted_part + first + rest
                done.append(f"re-ranked the queue (next up: {order[0]})")
        elif t == "skip":
            f = a.get("file")
            if isinstance(f, str) and f in todo_files and skips < 5:
                strategy.setdefault("skipped", [])
                if f not in strategy["skipped"]:
                    strategy["skipped"].append(f)
                skips += 1
                done.append(f"held back {f} ({str(a.get('reason', ''))[:80]})")
            else:
                refused.append(f"skip {f}")
        elif t == "unskip":
            f = a.get("file")
            if isinstance(f, str) and f in strategy["skipped"]:
                strategy["skipped"].remove(f)
                done.append(f"brought back {f}")
        elif t == "set_clip_length":
            if CFG.get("clip_exact_sec"):
                refused.append(f"clip length (owner fixed it at exactly {CFG['clip_exact_sec']}s)")
                continue
            if n_measured < 3:
                refused.append("clip length (not enough data yet)")
                continue
            cap = int(CFG.get("clip_max_sec", 60))  # the owner's maximum; the agent can never go above it
            try:
                lo = max(10, min(cap - 5, int(a.get("min"))))
                hi = max(lo + 5, min(cap, int(a.get("max"))))
            except (TypeError, ValueError):
                refused.append("clip length (bad numbers)")
                continue
            strategy["clip_min_sec"], strategy["clip_max_sec"] = lo, hi
            done.append(f"future clips will be {lo}-{hi}s")
        elif t == "set_guidance":
            for k in ("moment_guidance", "title_guidance", "hook_guidance"):
                if a.get(k):
                    strategy[k] = str(a[k])[:300]
            done.append("updated the style guide for future clips")
        elif t == "slot_preference":
            if n_measured < 4:
                refused.append("posting-time change (not enough data yet)")
                continue
            pin = list(dict.fromkeys(s for s in strs(a.get("pin")) if s in ARMS))[:2]
            avoid = list(dict.fromkeys(s for s in strs(a.get("avoid")) if s in ARMS and s not in pin))
            if len(ARMS) - len(avoid) < 2:
                avoid = avoid[:len(ARMS) - 2]
            strategy["pinned_slots"], strategy["avoid_slots"] = pin, avoid
            strategy["slot_pref_until"] = (now + timedelta(days=4)).isoformat()
            done.append(f"posting times: pinned {pin or 'none'}, avoiding {avoid or 'none'} (for 4 days)")
        elif t == "reclip":
            if len(todo) <= 8 and not strategy.get("vods_exhausted") and not busy("prepare.yml"):
                if subprocess.run(["gh", "workflow", "run", "prepare.yml"]).returncode == 0:
                    strategy["last_refill"] = {"time": now.isoformat(), "queue_total": len(queue)}
                    done.append("started re-clipping the VODs with the current style guide")
            else:
                refused.append("reclip (queue not low, VODs exhausted, or already running)")
        elif t == "pause":
            if not has_problems:
                refused.append("pause (no real problem found)")
                continue
            try:
                hours = max(1, min(24, int(a.get("hours", 0))))
            except (TypeError, ValueError):
                hours = 0
            if hours:
                strategy["pause_until"] = (now + timedelta(hours=hours)).isoformat()
                strategy["pause_reason"] = str(a.get("reason", ""))[:200]
                done.append(f"paused posting for {hours}h: {strategy['pause_reason']}")
        elif t:
            refused.append(t)
    return done, refused


# ------------------------------------------------------------------ 3. main loop
def main():
    queue, state = load(QUEUE, []), load(STATE, {"posted": []})
    strategy, memory = load(STRATEGY, {}), load(MEMORY, {"log": [], "hypotheses": []})
    now = datetime.now(timezone.utc)

    # expire temporary slot preferences
    if strategy.get("slot_pref_until") and now > datetime.fromisoformat(strategy["slot_pref_until"]):
        for k in ("pinned_slots", "avoid_slots", "slot_pref_until"):
            strategy.pop(k, None)

    yt = youtube()
    try:
        brain.refresh_stats(yt, state["posted"], now)  # in memory only; daily.py owns state.json
    except Exception as e:
        print("stats refresh failed:", e)

    posted_files = {p["file"] for p in state["posted"]}
    todo = [c for c in queue if c["file"] not in posted_files]
    problems = health(state, queue, todo, now)
    measured = brain.measured(state["posted"])

    # self-heal placeholder titles
    if any(GENERIC in c.get("title", "") for c in todo) and not busy("retitle.yml"):
        subprocess.run(["gh", "workflow", "run", "retitle.yml"])

    fmt = {c["file"]: c.get("format", "v1") for c in queue}
    recent = [{k: p.get(k) for k in ("title", "hook", "source", "slot", "duration", "views_24h", "views",
                                     "likes", "comments")} | {"format": fmt.get(p.get("file"), "v1")}
              | {"hours_live": round((now - datetime.fromisoformat(p["publish_at"])).total_seconds() / 3600)}
              for p in state["posted"][-15:] if p.get("slot") != "test"]
    facts = {
        "measured_shorts": len(measured),
        "by_slot": brain.group_stats(state["posted"], lambda p: p.get("slot")),
        "by_pov": brain.group_stats(state["posted"], lambda p: p.get("source")),
        "by_length": brain.group_stats(state["posted"], brain.length_bucket),
        "untested_slots": [a for a in ARMS if a not in brain.group_stats(state["posted"], lambda p: p.get("slot"))],
    }
    queue_view = [{"file": c["file"], "title": c.get("title"), "hook": c.get("hook"), "pov": c.get("source"),
                   "seconds": c.get("duration"), "said": (c.get("said") or "")[:160],
                   "held_back": c["file"] in strategy.get("skipped", [])} for c in todo[:20]]

    prompt = f"""You are the autonomous manager of a YouTube Shorts clipping channel (Fortnite clips of SypherPK,
Replays and Maddynf for a paid clipping campaign: $2 per 1,000 views, payouts only once a Short passes 10,000 views).
Your goal: maximise total views and the number of Shorts that pass 10,000 views.
The owner must submit each Short within 30 minutes of posting, so posting times are limited to these IST slots
when the owner is awake: {ARMS}. The code posts {CFG.get("ramp_posts_per_day", 1)} Short a day until {CFG.get("ramp_until")}
(new-channel ramp), then {CFG.get("posts_per_day", 2)} a day, at slots it plans with a bandit (best + one to test).
Clips marked format "v2" are the new style (15-35s, specific hook, zoomed game); compare v2 against older clips.

Think like an analyst: compare against your earlier hypotheses, decide what the data now says, and act.
With little data (measured_shorts < 4) focus on improving titles/order and stating hypotheses; do not over-react
to one video. Be specific and evidence-based. Never break campaign rules: English only, titles must name
Sypher, Replays or Maddynf, positive tone (never mock them), real footage only.

TODAY (UTC): {now.isoformat()[:16]}
HEALTH PROBLEMS FOUND BY CODE: {problems or "none"}
PERFORMANCE FACTS: {json.dumps(facts)}
RECENT SHORTS: {json.dumps(recent)}
QUEUE (next up first; 'said' = what the streamers say in the clip): {json.dumps(queue_view)}
CURRENT STRATEGY: {json.dumps({k: v for k, v in strategy.items() if k not in ('last_refill',)})}
YOUR MEMORY (earlier days): {json.dumps({"hypotheses": memory.get("hypotheses", [])[-8:], "log": memory.get("log", [])[-5:]})}

Available actions (use only what the evidence supports; an empty list is fine):
- {{"type":"retitle","file":"...","title":"..."}}  (unposted only, max 10/day, <=60 chars, no hashtags)
- {{"type":"reorder","order":["file", ...]}}  (best clips first)
- {{"type":"skip","file":"...","reason":"..."}} / {{"type":"unskip","file":"..."}}
- {{"type":"set_clip_length","min":int,"max":int}}  (not allowed now: the owner fixed clip length at {CFG.get("clip_exact_sec")}s)
- {{"type":"set_guidance","moment_guidance":"...","title_guidance":"...","hook_guidance":"..."}}
- {{"type":"slot_preference","pin":["HH:MM"],"avoid":["HH:MM"]}}  (needs 4+ measured; lasts 4 days)
- {{"type":"reclip"}}  (only if the queue is low)
- {{"type":"pause","hours":int,"reason":"..."}}  (only for a real problem, max 24h)

Return ONLY JSON:
{{"health": "one line: is posting working, and what is wrong if anything",
 "insights": "2-4 sentences on what the data shows",
 "hypotheses": [{{"id":"short-id","statement":"...","status":"testing|supported|rejected","evidence":"..."}}],
 "actions": [ ... ],
 "message_to_owner": "1-3 friendly sentences: anything the owner should do or know"}}"""

    decision = {}
    try:
        decision = json.loads(call_gemini(os.environ["GEMINI_API_KEY"], prompt, 0.4))
        if isinstance(decision, list):
            decision = decision[0] if decision else {}
    except Exception as e:
        print("agent reasoning failed:", e)
    if not isinstance(decision, dict):
        decision = {}
    for k in ("health", "insights", "message_to_owner"):  # keep reports and memory small and readable
        if k in decision:
            decision[k] = str(decision[k])[:600] if decision[k] is not None else None
    if isinstance(decision.get("hypotheses"), list):
        decision["hypotheses"] = [{kk: str(vv)[:300] for kk, vv in h.items()}
                                  for h in decision["hypotheses"] if isinstance(h, dict)][:12]

    done, refused = apply_actions(decision.get("actions", []), queue, todo, strategy, len(measured), now,
                                  has_problems=bool(problems))

    # backup refill in plain code (works even when Gemini is down)
    if len(todo) <= CFG["low_queue_warning"] and not strategy.get("vods_exhausted") and not busy("prepare.yml"):
        refill = strategy.get("last_refill")
        if refill and now - datetime.fromisoformat(refill["time"]) < timedelta(days=2):
            pass  # a refill started recently
        elif refill and len(queue) <= refill["queue_total"]:
            strategy["vods_exhausted"] = True
            problems.append("these VODs have no fresh moments left — send Claude a new campaign")
        elif not any("re-clipping" in d for d in done):
            if subprocess.run(["gh", "workflow", "run", "prepare.yml"]).returncode == 0:
                strategy["last_refill"] = {"time": now.isoformat(), "queue_total": len(queue)}
                done.append("queue low — started re-clipping the VODs")
    save(QUEUE, queue)
    strategy["last_review"] = now.isoformat()
    save(STRATEGY, strategy)
    if isinstance(decision.get("hypotheses"), list):
        memory["hypotheses"] = decision["hypotheses"][-12:]
    memory["log"] = (memory.get("log", []) + [{
        "date": now.isoformat()[:10], "health": decision.get("health"), "insights": decision.get("insights"),
        "done": done, "refused": refused, "problems": problems}])[-30:]
    save(MEMORY, memory)

    # report
    text = "🧠 ClipBot daily check\n"
    text += ("✅ Posting is working." if not problems else "⚠️ Problems:\n• " + "\n• ".join(problems)) + "\n"
    if decision.get("health"):
        text += f"\nHealth: {decision['health']}"
    if decision.get("insights"):
        text += f"\nWhat I see: {decision['insights']}"
    if done:
        text += "\nWhat I changed:\n• " + "\n• ".join(done[:12])
    tested = [h for h in decision.get("hypotheses", []) if isinstance(h, dict)][:3]
    if tested:
        text += "\nTesting: " + "; ".join(f"{h.get('statement')} [{h.get('status')}]" for h in tested)
    if decision.get("message_to_owner"):
        text += f"\n\n{decision['message_to_owner']}"
    if not decision:
        text += "\n(Gemini was unavailable today; I only ran the health check.)"
    telegram(text)


if __name__ == "__main__":
    main()
