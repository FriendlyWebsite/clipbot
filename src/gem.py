"""Shared Gemini helper: tries several models and retries when one is busy, so a single
overloaded or retired model never breaks ClipBot."""
import re
import time

import requests

API = "https://generativelanguage.googleapis.com/v1beta/models"
SKIP = ("lite", "image", "tts", "live", "audio", "embed", "exp", "preview", "8b", "learnlm",
        "robotics", "computer", "nano", "gemma", "omni", "customtools")
RELIABLE = ["gemini-flash-latest", "gemini-2.5-flash"]          # usually answer even when newer ones are busy
LITE = ["gemini-flash-lite-latest", "gemini-2.5-flash-lite"]   # lighter, rarely overloaded
LAST_RESORT = ["gemini-pro-latest", "gemini-2.5-pro"]


def models(key):
    """Stable Gemini text models for this key, best first."""
    try:
        r = requests.get(f"{API}?key={key}&pageSize=300", timeout=30)
        r.raise_for_status()
        names = [m["name"].split("/")[-1] for m in r.json().get("models", [])
                 if "generateContent" in m.get("supportedGenerationMethods", [])]
    except Exception as e:
        print("Could not list Gemini models:", e, flush=True)
        names = []

    def score(n):
        v = re.search(r"gemini-(\d+(?:\.\d+)?)", n)
        return ("flash" in n, float(v.group(1)) if v else 0, -len(n))
    good = sorted([n for n in names if n.startswith("gemini") and not any(s in n for s in SKIP)],
                  key=score, reverse=True)
    out = []
    for n in RELIABLE + LITE + good[:3] + LAST_RESORT:
        if n not in out:
            out.append(n)
    return out


def call_gemini(key, prompt, temperature=0.7, budget=420):
    """Return Gemini's JSON text. Each round gives every model one quick try (busy models are skipped
    instead of waited on), then backs off and goes round again until the time budget runs out."""
    errors = []
    deadline = time.time() + budget
    names = models(key)
    for rnd in range(4):
        for name in list(names):
            left = deadline - time.time()
            if left < 5:
                raise RuntimeError(f"Gemini busy for {budget // 60} minutes: " + "; ".join(errors[-6:]))
            try:
                r = requests.post(f"{API}/{name}:generateContent?key={key}", json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": temperature},
                }, timeout=min(70, left))
            except requests.RequestException as e:
                errors.append(f"{name}: {type(e).__name__}")
                continue
            if r.status_code == 200:
                try:
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    print(f"Gemini answered using {name}", flush=True)
                    return text
                except (KeyError, IndexError, ValueError) as e:
                    errors.append(f"{name}: unreadable answer ({e})")
                    continue
            errors.append(f"{name}: HTTP {r.status_code}")
            if r.status_code in (400, 403, 404):
                names.remove(name)  # this model will never work for this key
        if not names:
            break
        time.sleep(min(15 * (rnd + 1), max(0, deadline - time.time() - 5)))
    raise RuntimeError("All Gemini models failed: " + "; ".join(errors[-8:]))
