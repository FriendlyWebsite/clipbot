"""Merge per-source queue files into queue.json, alternating sources so posts vary."""
import json
import sys
from itertools import zip_longest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
queue_path = ROOT / "queue.json"
existing = json.loads(queue_path.read_text()) if queue_path.exists() else []
known = {c["file"] for c in existing}

lists = []
for f in sorted(Path(sys.argv[1]).rglob("queue.json")):
    lists.append([c for c in json.loads(f.read_text()) if c["file"] not in known])

merged = existing + [c for group in zip_longest(*lists) for c in group if c]
queue_path.write_text(json.dumps(merged, indent=2))
print(f"queue now has {len(merged)} clips ({len(merged) - len(existing)} new)")
