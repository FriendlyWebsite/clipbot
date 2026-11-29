"""Commit and push state files without ever losing a record.

If someone else pushed in the meantime, merge the JSON (union of posted Shorts) instead of failing.
Usage: python src/save_state.py "commit message" file1.json [file2.json ...]
"""
import json
import subprocess
import sys
import time


def git(*args, check=True):
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {r.stderr.strip()[:300]}")
    return r


def merge_state(mine, theirs):
    """posted: union by video_id (my copy wins for the same video); other keys: mine, plus union of lists."""
    out = dict(theirs)
    out.update({k: v for k, v in mine.items() if k not in ("posted", "plan_history", "bad_clips")})
    by_id = {}
    for p in theirs.get("posted", []) + mine.get("posted", []):
        key = p.get("video_id") or ("file:" + p.get("file", ""))
        by_id[key] = {**by_id.get(key, {}), **p}
    out["posted"] = sorted(by_id.values(), key=lambda p: p.get("publish_at") or "")
    hist = {}
    for h in theirs.get("plan_history", []) + mine.get("plan_history", []):
        hist[h.get("date")] = h
    out["plan_history"] = sorted(hist.values(), key=lambda h: h.get("date") or "")[-30:]
    out["bad_clips"] = sorted(set(theirs.get("bad_clips", [])) | set(mine.get("bad_clips", [])))
    if not out["bad_clips"]:
        out.pop("bad_clips")
    return out


def merge_file(name, mine, theirs):
    if name == "state.json":
        return merge_state(mine, theirs)
    if isinstance(mine, dict) and isinstance(theirs, dict):
        return {**theirs, **mine}
    return mine  # queue.json: the job that just ran has the newest view of it


def main():
    msg, files = sys.argv[1], sys.argv[2:]
    git("config", "user.name", "clipbot")
    git("config", "user.email", "clipbot@users.noreply.github.com")
    mine = {}
    for f in files:
        try:
            mine[f] = json.load(open(f))
        except (OSError, ValueError):
            pass
    if not mine:
        print("nothing to save")
        return
    for attempt in range(6):
        git("fetch", "origin", "main")
        git("reset", "--hard", "origin/main")  # start from the newest remote version
        changed = False
        for f, data in mine.items():
            theirs = None
            for back in range(8):  # newest readable version (skips a corrupted commit)
                r = git("show", f"origin/main~{back}:{f}", check=False)
                if r.returncode != 0:
                    break
                try:
                    theirs = json.loads(r.stdout)
                    break
                except ValueError:
                    continue
            new = merge_file(f, data, theirs) if theirs is not None else data
            if new != theirs:
                with open(f, "w") as fh:
                    json.dump(new, fh, indent=2)
                git("add", f)
                changed = True
        if not changed:
            print("remote already has everything")
            return
        git("commit", "-m", msg)
        if git("push", "origin", "HEAD:main", check=False).returncode == 0:
            print(f"saved on attempt {attempt + 1}")
            return
        time.sleep(3 + attempt * 4)
    raise SystemExit("could not push after 6 attempts")


if __name__ == "__main__":
    main()
