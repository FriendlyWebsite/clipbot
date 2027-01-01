"""The story bot's doctor: when a run fails (or the daily Short never happens) it works out why and fixes it.

  python src/story/doctor.py failed <run_id>   -> called right after a failed Story Short run
  python src/story/doctor.py watch             -> hourly: do a planned retry, or start the day's Short if it was missed

How it decides: known problems have a fixed cure; anything else goes to Gemini together with the error log, and
Gemini picks one of the safe actions below. It never posts twice (it checks whether the video already went up),
tries at most 3 times a day, and tells you on Telegram what happened and what it did. Problems only a person can
fix (an expired YouTube login, a missing secret) are sent to you straight away with the steps to fix them.

Actions it can take:
  rerun_failed     redo only the parts that failed (same story) - for hiccups: network, a crashed machine
  restart          start the day's Short again from the beginning
  restart_fast     start again with a quicker, lighter render - when rendering ran out of time
  wait_then_retry  try again in 1-3 hours - when YouTube or Gemini is over its limit or busy
  alert_only       don't retry; tell the owner exactly what to do
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
STATE = ROOT / "doctor_state.json"
STORIES = ROOT / "stories_state.json"
WORKFLOW = "story.yml"
MAX_TRIES = 3
IST = timezone(timedelta(hours=5, minutes=30))
ACTIONS = ["rerun_failed", "restart", "restart_fast", "wait_then_retry", "alert_only"]


def load(path, default):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


S = load(STATE, {})
now = datetime.now(timezone.utc)
today = now.astimezone(IST).strftime("%Y-%m-%d")
if S.get("day") != today:
    S.update({"day": today, "tries": 0, "done": []})


def save():
    S["log"] = S.get("log", [])[-40:]
    STATE.write_text(json.dumps(S, indent=2, ensure_ascii=False))


def tg(text):
    print("TG>", text, flush=True)
    tok, chat = os.environ.get("TG_BOT_TOKEN"), os.environ.get("TG_CHAT_ID")
    if tok and chat:
        try:
            requests.post(f"https://api.telegram.org/bot{tok}/sendMessage",
                          json={"chat_id": chat, "text": "🩺 " + text[:3900], "disable_web_page_preview": True},
                          timeout=30)
        except requests.RequestException as e:
            print("telegram failed:", e)


def gh(*args, check=True):
    r = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"gh {' '.join(args)}: {r.stderr.strip()[:500]}")
    return r.stdout


def posted_within(hours):
    for s in load(STORIES, {}).get("stories", [])[-5:]:
        try:
            if now - datetime.fromisoformat(s["publish_at"]) < timedelta(hours=hours):
                return s
        except (KeyError, ValueError):
            pass
    return None


def story_busy():
    runs = json.loads(gh("run", "list", "--workflow", WORKFLOW, "--limit", "5", "--json", "status") or "[]")
    return any(r["status"] in ("queued", "in_progress", "waiting", "pending", "requested") for r in runs)


# ------------------------------------------------------------------ diagnosis
HUMAN = [  # problems a retry can't fix -> tell the owner what to do
    (r"invalid_grant|Token has been expired or revoked|unauthorized_client",
     "The YouTube login for the story channel has expired. On your PC run: python src\\get_token.py "
     "client_secret.json, sign in with the story channel, and paste the new token into the GitHub secret "
     "YT_STORY_REFRESH_TOKEN (Settings → Secrets → Actions)."),
    (r"API key not valid|API_KEY_INVALID|PERMISSION_DENIED.*generativelanguage",
     "The Gemini API key stopped working. Make a new key at aistudio.google.com/apikey and paste it into the "
     "GitHub secret GEMINI_API_KEY."),
    (r"KeyError: '(YT_|GEMINI|TG_)\w+'|environment variable .*(YT_|GEMINI)\w* (is )?(not set|missing)",
     "A GitHub secret the bot needs is missing. Check Settings → Secrets → Actions in the clipbot repo."),
    (r"youtubeSignupRequired|channelSuspended|account.*(suspended|terminated)",
     "YouTube refused the upload because of a problem with the channel itself. Open YouTube Studio and check "
     "for warnings."),
]
KNOWN = [  # problems with a fixed cure
    (r"quotaExceeded|uploadLimitExceeded|rateLimitExceeded|dailyLimitExceeded", "wait_then_retry",
     "YouTube's daily upload limit was hit"),
    (r"RESOURCE_EXHAUSTED|429 Too Many Requests|overloaded|UNAVAILABLE.*503|all Gemini models failed", "wait_then_retry",
     "Gemini was busy or over its free limit"),
    (r"exceeded the maximum execution time|The job running on runner .* has exceeded|timed out after|"
     r"too many frames missing|##\[error\]The operation was canceled", "restart_fast", "rendering took too long"),
    (r"could not write a usable|could not write a Flow story", "restart", "the story writer gave up"),
    (r"Connection reset|ConnectionError|Temporary failure in name resolution|502 Bad Gateway|"
     r"Could not resolve host|ECONNRESET|lost communication with the server|runner has received a shutdown",
     "rerun_failed", "a network or machine hiccup"),
]
LADDER = ["rerun_failed", "restart", "restart_fast"]


def ask_gemini(log, jobs):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    from gem import call_gemini
    prompt = f"""You are the on-call engineer for an automated YouTube Shorts bot (GitHub Actions). One run of the
workflow "Story Short" failed. Jobs: prep (Gemini writes the story, edge-tts records the voice) -> 20 render
machines (Blender draws the frames) -> assemble (ffmpeg makes the video, then it is uploaded to YouTube).
Failed jobs and steps: {json.dumps(jobs)[:1500]}
Actions already tried today: {S.get('done')}
End of the error log:
{log[-7000:]}

Pick ONE action:
- rerun_failed: redo only the failed jobs with the same story (random hiccup: network, a crashed machine, flaky
  download, a one-off error that will likely not happen again)
- restart: run the whole thing again from the start (the story/voice step failed in a way that may go away)
- restart_fast: run again with a lighter, quicker render (rendering too slow, out of memory, timeouts)
- wait_then_retry: wait 1-3 hours then retry (an API limit, quota or overload)
- alert_only: retrying cannot help (a credential, secret, account problem, or a real bug in the code that will
  fail the same way every time) - then also say exactly what the owner must change
Don't pick an action already tried today unless it is clearly the right one. Reply ONLY with JSON:
{{"cause": "one plain sentence a non-programmer understands", "action": "...", "wait_hours": 1,
  "owner_fix": "if alert_only: the exact fix, else empty"}}"""
    try:
        d = json.loads(call_gemini(key, prompt, 0.2, budget=240))
        d = d[0] if isinstance(d, list) else d
        if d.get("action") in ACTIONS:
            return d
    except Exception as e:
        print("Gemini diagnosis failed:", e, flush=True)
    return None


def diagnose(log, jobs):
    for pat, fix in HUMAN:
        if re.search(pat, log, re.I):
            return {"cause": "needs you", "action": "alert_only", "owner_fix": fix}
    for pat, action, cause in KNOWN:
        if re.search(pat, log, re.I):
            if action in S["done"] and action in LADDER:  # tried that already today -> go one step further
                action = LADDER[min(LADDER.index(action) + 1, len(LADDER) - 1)]
            return {"cause": cause, "action": action, "wait_hours": 2}
    d = ask_gemini(log, jobs)
    if d:
        d["cause"] = "Gemini's diagnosis: " + str(d.get("cause", ""))
        return d
    nxt = next((a for a in LADDER if a not in S["done"]), "alert_only")
    return {"cause": "unknown error (no known pattern, Gemini unavailable)", "action": nxt}


# ------------------------------------------------------------------ actions
def act(action, run_id, wait_hours=2):
    if action == "rerun_failed" and run_id:
        gh("run", "rerun", str(run_id), "--failed")
        return "I'm redoing just the parts that failed (same story)."
    if action == "restart":
        gh("workflow", "run", WORKFLOW, "-f", "post=true")
        return "I started the Short again from the beginning."
    if action == "restart_fast":
        gh("workflow", "run", WORKFLOW, "-f", "post=true", "-f", "samples=8")
        return "I started it again with a lighter, faster render."
    if action == "wait_then_retry":
        h = max(1, min(3, int(wait_hours or 2)))
        S["pending"] = {"after": (now + timedelta(hours=h)).isoformat(), "run_id": run_id}
        return f"I'll try again automatically in about {h} hour{'s' if h > 1 else ''}."
    return None


def failed(run_id):
    info = json.loads(gh("run", "view", str(run_id), "--json", "jobs,url,displayTitle"))
    steps_ok = {st["name"] for j in info["jobs"] for st in j.get("steps", []) if st.get("conclusion") == "success"}
    bad = [{"job": j["name"], "steps": [st["name"] for st in j.get("steps", []) if st.get("conclusion") == "failure"]}
           for j in info["jobs"] if j.get("conclusion") == "failure"]
    url = info.get("url", "")
    if "Post it" in steps_ok or posted_within(6):
        tg(f"A step failed after today's Short was already posted, so nothing is missing and I won't post again. "
           f"Failed: {bad}. {url}")
        S["log"] = S.get("log", []) + [{"t": now.isoformat(), "run": run_id, "action": "none (already posted)"}]
        save()
        return
    log = gh("run", "view", str(run_id), "--log-failed", check=False)[-20000:] or json.dumps(bad)
    d = diagnose(log, bad)
    action = d["action"]
    if S["tries"] >= MAX_TRIES and action != "alert_only":
        action = "alert_only"
        d["owner_fix"] = d.get("owner_fix") or "I already tried 3 times today. Tomorrow's run will try again by itself."
    result = None
    if action != "alert_only":
        try:
            result = act(action, run_id, d.get("wait_hours"))
            S["tries"] += 1
            S["done"].append(action)
        except Exception as e:
            result = None
            d["owner_fix"] = f"My fix didn't start ({e})."
            action = "alert_only"
    S["log"] = S.get("log", []) + [{"t": now.isoformat(), "run": run_id, "cause": d.get("cause"), "action": action}]
    save()
    if action == "alert_only":
        tg(f"Today's Short failed and I can't fix this one myself.\nWhy: {d.get('cause')}\n"
           f"What to do: {d.get('owner_fix') or 'see the log'}\n{url}")
    else:
        tg(f"Today's Short failed ({d.get('cause')}). {result} Try {S['tries']}/{MAX_TRIES} today.\n{url}")


def watch():
    p = S.get("pending")
    if p and now >= datetime.fromisoformat(p["after"]):
        S.pop("pending")
        if posted_within(20):
            print("already posted; dropping the planned retry")
        elif not story_busy():
            act("restart", None)
            tg("Retrying today's Short now, as planned.")
    # the daily Short starts ~4:10 AM IST and takes ~30 min; by 9 AM it must be up (GitHub can start schedules late)
    local = now.astimezone(IST)
    if local.hour >= 9 and not posted_within(22) and not S.get("pending") and S["tries"] < MAX_TRIES \
            and "watch_start" not in S["done"] and not story_busy():
        act("restart", None)
        S["tries"] += 1
        S["done"].append("watch_start")
        tg("No Short went up in the last 22 hours and nothing was running (GitHub may have skipped the "
           "schedule, or a failure went unnoticed), so I started today's Short.")
    save()


if __name__ == "__main__":
    if sys.argv[1] == "failed":
        failed(sys.argv[2])
    else:
        watch()
