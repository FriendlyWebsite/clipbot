"""ClipBot's measuring and planning core (plain code, no AI, so it always works).

- Measures every Short fairly: views after its first 24 hours ("views_24h").
- Plans each day's posting times with a bandit: one slot that has worked best so far
  ("exploit") plus one slot that still needs testing ("explore").
- Respects nudges the AI agent leaves in strategy.json (pinned / avoided slots, pause).
"""
import math
from datetime import datetime, timedelta, timezone

NAMES = ("sypher", "replays", "maddynf")


def num(v):
    """A clean non-negative number, or None for anything odd (strings, NaN, negatives)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if f == f and f >= 0 else None


def when(p):
    try:
        return datetime.fromisoformat(str(p.get("publish_at")).replace("Z", "+00:00"))
    except ValueError:
        return None


def score(p):
    """Fair performance score for a posted Short: log of its 24-hour views (None until known)."""
    v = num(p.get("views_24h")) if isinstance(p, dict) else None
    return None if v is None else math.log1p(v)


def measured(posted):
    return [p for p in posted if isinstance(p, dict) and score(p) is not None and p.get("slot") != "test"]


def refresh_stats(yt, posted, now):
    """Update views/likes/comments for recent Shorts; freeze views_24h once a Short is 24h old."""
    recent = [p for p in posted if isinstance(p, dict) and p.get("video_id") and when(p)
              and now - when(p) < timedelta(days=10)]
    for i in range(0, len(recent), 50):
        batch = recent[i:i + 50]
        res = yt.videos().list(part="statistics,status", id=",".join(p["video_id"] for p in batch)).execute()
        info = {it.get("id"): it for it in (res or {}).get("items") or [] if isinstance(it, dict)}
        for p in batch:
            it = info.get(p["video_id"])
            if not it:
                p["missing"] = True  # deleted or removed from YouTube
                continue
            p.pop("missing", None)
            s = it.get("statistics") or {}
            p["views"] = int(num(s.get("viewCount")) or 0)
            p["likes"] = int(num(s.get("likeCount")) or 0)
            p["comments"] = int(num(s.get("commentCount")) or 0)
            p["privacy"] = (it.get("status") or {}).get("privacyStatus")
            p["upload_status"] = (it.get("status") or {}).get("uploadStatus")
            age = now - when(p)
            if p.get("views_24h") is None and age >= timedelta(hours=24):
                p["views_24h"] = p["views"]


def group_stats(posted, key):
    """Average score per value of "key" (slot, source, length bucket)."""
    groups = {}
    for p in measured(posted):
        k = key(p)
        if k is not None:
            groups.setdefault(k, []).append(score(p))
    return {k: {"n": len(v), "avg_views_24h": round(math.expm1(sum(v) / len(v)))} for k, v in groups.items()}


def length_bucket(p):
    d = num(p.get("duration"))
    if not d:
        return None
    return "short (<30s)" if d < 30 else "medium (30-45s)" if d < 45 else "long (45s+)"


def plan_slots(posted, arms, strategy, default_slot, per_day=2):
    """Pick today's posting times: best-so-far + most-worth-testing (UCB bandit)."""
    def slot_list(v):
        return [s for s in v if isinstance(s, str)] if isinstance(v, list) else []
    strategy = strategy if isinstance(strategy, dict) else {}
    arms = list(dict.fromkeys(arms))
    per_day = max(1, min(int(per_day), len(arms)))
    avoid = set(slot_list(strategy.get("avoid_slots")))
    usable = [a for a in arms if a not in avoid]
    if len(usable) < per_day:
        usable = list(arms)
    pinned = list(dict.fromkeys(a for a in slot_list(strategy.get("pinned_slots")) if a in usable))[:per_day]
    if len(pinned) >= per_day:
        return pinned

    data = {a: [] for a in usable}
    for p in measured(posted):
        if p.get("slot") in data:
            data[p["slot"]].append(score(p))
    allv = [x for v in data.values() for x in v]
    overall = sum(allv) / len(allv) if allv else 0.0
    total = len(allv)

    def mean(a):  # shrink small samples toward the overall average
        v = data[a]
        return (sum(v) + overall) / (len(v) + 1)

    def ucb(a):
        return mean(a) + math.sqrt(2 * math.log(total + 2) / (len(data[a]) + 1))

    chosen = list(pinned)
    tried = [a for a in usable if data[a]]
    if not chosen:
        best = max(tried, key=mean) if len(tried) >= 2 and total >= 4 else (
            default_slot if default_slot in usable else usable[0])
        chosen.append(best)
    rest = [a for a in usable if a not in chosen]
    while len(chosen) < per_day and rest:
        under = [a for a in rest if len(data[a]) < 3]
        if total >= 20 and not under:
            nxt = max(rest, key=mean)  # enough evidence everywhere: just use the best times
        elif total >= 20:
            nxt = max(under, key=ucb)  # finish testing the few times still short on data
        else:
            nxt = max(rest, key=ucb)   # early on: explore
        chosen.append(nxt)
        rest.remove(nxt)
    return chosen
