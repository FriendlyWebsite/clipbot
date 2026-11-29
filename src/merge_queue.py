"""Merge per-source queue files into queue.json, alternating sources so posts vary.

Skips new clips that show the same moment as another clip (the 3 streams are the same session from
3 POVs). With REPLACE_OLD=true, unposted old-format clips are dropped so the new clips post first.
"""
import json
import os
import re
import sys
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
queue_path = ROOT / "queue.json"
state_path = ROOT / "state.json"


def load(p, default):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return default


def shingles(text):
    w = re.findall(r"[a-z0-9']+", (text or "").lower())
    return {" ".join(w[i:i + 3]) for i in range(len(w) - 2)}


def same_moment(a, b):
    A, B = shingles(a), shingles(b)
    return len(A) >= 10 and len(B) >= 10 and len(A & B) / min(len(A), len(B)) >= 0.12


existing = load(queue_path, [])
posted = {p.get("file") for p in load(state_path, {}).get("posted", [])}
if os.environ.get("REPLACE_OLD") == "true":
    dropped = [c["file"] for c in existing if c["file"] not in posted]
    existing = [c for c in existing if c["file"] in posted]
    print(f"dropped {len(dropped)} unposted old clips")
known = {c["file"] for c in existing}
taken = [c.get("said") for c in existing if c.get("said")]

lists = []
for f in sorted(Path(sys.argv[1]).rglob("queue.json")):
    lists.append([c for c in load(f, []) if isinstance(c, dict) and c.get("file") not in known])

new = []
for group in zip_longest(*lists):
    for c in group:
        if not c:
            continue
        if any(same_moment(c.get("said"), t) for t in taken):
            print(f"skip {c['file']}: same moment as another clip")
            continue
        new.append(c)
        taken.append(c.get("said"))

merged = existing + new
queue_path.write_text(json.dumps(merged, indent=2))
print(f"queue now has {len(merged)} clips ({len(new)} new)")
