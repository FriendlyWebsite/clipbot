"""Give queued clips real titles: transcribe each unposted clip and ask Gemini for a title.

Usage: python src/retitle.py            (only clips with the generic fallback title)
       python src/retitle.py --all      (every unposted clip)
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import requests

from gem import call_gemini

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
QUEUE = ROOT / "queue.json"
STATE = ROOT / "state.json"
DL = ROOT / "dl"
GENERIC = "went CRAZY here"


def log(msg):
    print(msg, flush=True)


def fail(msg):
    print(f"::error::{msg}", flush=True)
    sys.exit(1)


def gemini_model(key):
    import re
    r = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={key}&pageSize=200", timeout=30)
    if r.status_code != 200:
        fail(f"Gemini model list failed: HTTP {r.status_code} {r.text[:300]}")
    names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
             if "generateContent" in m.get("supportedGenerationMethods", [])]
    log("Models available: " + ", ".join(names))
    skip = ("lite", "image", "tts", "live", "audio", "embed", "exp", "preview", "8b", "learnlm",
            "robotics", "computer", "nano", "gemma")

    def score(n):
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        return (not any(s in n for s in skip), "flash" in n, float(v.group(1)) if v else 0, -len(n))
    cands = [n for n in names if n.startswith("gemini")]
    if not cands:
        fail("No Gemini models available for this API key.")
    best = max(cands, key=score)
    log(f"Using Gemini model: {best}")
    return best


def main():
    key = os.environ.get("GEMINI_API_KEY") or fail("GEMINI_API_KEY secret is missing.")
    queue = json.loads(QUEUE.read_text())
    posted = {p["file"] for p in json.loads(STATE.read_text())["posted"]} if STATE.exists() else set()
    todo = [c for c in queue if c["file"] not in posted and ("--all" in sys.argv or GENERIC in c.get("title", "")
                                                             or not c.get("said"))]
    log(f"{len(todo)} clips need titles")
    if not todo:
        return

    from faster_whisper import WhisperModel
    model = WhisperModel(CFG["whisper_model"], device="cpu", compute_type="int8")
    DL.mkdir(exist_ok=True)
    items = []
    for c in todo:
        subprocess.run(["gh", "release", "download", "clips", "-p", c["file"], "-D", str(DL), "--clobber"], check=True)
        segs, _ = model.transcribe(str(DL / c["file"]), vad_filter=True)  # reads the mp4 directly
        text = " ".join(s.text.strip() for s in segs)[:800]
        items.append({"file": c["file"], "pov": c.get("source"), "said": text})
        c["said"] = text[:300]  # kept so the agent can judge clips by their content
        log(f"{c['file']}: {text[:80]!r}")

    if "--all" not in sys.argv and not any(GENERIC in c.get("title", "") for c in todo):
        QUEUE.write_text(json.dumps(queue, indent=2))
        log("No placeholder titles; saved what each clip says (no Gemini call needed).")
        return

    prompt = f"""These are YouTube Shorts clipped from a Fortnite stream where SypherPK, Replays and Maddynf play together.
For each clip, using what was said, write a catchy English YouTube Shorts title (max 60 characters).
Rules: must name Sypher, Replays or Maddynf; positive tone (never mock them); no hashtags; every title different.
Return ONLY a JSON array: [{{"file": "...", "title": "..."}}]

Clips:
{json.dumps(items)}"""
    try:
        text = call_gemini(key, prompt, 0.8)
    except RuntimeError as e:
        fail(str(e))
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            data = next((v for v in data.values() if isinstance(v, list)), [])
        titles = {t["file"]: t["title"].strip() for t in (data if isinstance(data, list) else [])
                  if isinstance(t, dict) and isinstance(t.get("file"), str)
                  and isinstance(t.get("title"), str) and t["title"].strip() and "#" not in t["title"]}
    except Exception as e:
        fail(f"Could not read Gemini's answer ({e}): {text[:400]}")

    changed = 0
    for c in queue:
        if c["file"] in titles and (GENERIC in c.get("title", "") or "--all" in sys.argv):
            c["title"] = titles[c["file"]][:90]
            changed += 1
            log(f"{c['file']} -> {c['title']}")
    QUEUE.write_text(json.dumps(queue, indent=2))
    log(f"Retitled {changed} clips")
    if changed == 0 and any(GENERIC in c.get("title", "") for c in todo):
        fail("Gemini answered but returned no usable titles.")


if __name__ == "__main__":
    main()
