"""Shared Gemini helper: tries several models and retries when one is busy, so a single
overloaded or retired model never breaks ClipBot."""
import re
import time

import requests

API = "https://generativelanguage.googleapis.com/v1beta/models"
SKIP = ("lite", "image", "tts", "live", "audio", "embed", "exp", "preview", "8b", "learnlm",
        "robotics", "computer", "nano", "gemma", "omni", "customtools")
FALLBACKS = ["gemini-flash-latest", "gemini-2.5-flash", "gemini-pro-latest", "gemini-2.5-pro"]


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
    for n in good[:4] + FALLBACKS:
        if n not in out:
            out.append(n)
    return out


def call_gemini(key, prompt, temperature=0.7):
    """Return Gemini's JSON text. Tries models in order; retries busy ones briefly."""
    errors = []
    deadline = time.time() + 300  # never wait more than 5 minutes in total
    for name in models(key):
        for attempt in range(3):
            if time.time() > deadline:
                raise RuntimeError("Gemini busy for 5 minutes: " + "; ".join(errors[-6:]))
            try:
                r = requests.post(f"{API}/{name}:generateContent?key={key}", json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": temperature},
                }, timeout=90)
            except requests.RequestException as e:
                errors.append(f"{name}: {e}")
                time.sleep(5)
                continue
            if r.status_code == 200:
                try:
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    print(f"Gemini answered using {name}", flush=True)
                    return text
                except (KeyError, IndexError, ValueError) as e:
                    errors.append(f"{name}: unreadable answer ({e})")
                    break
            errors.append(f"{name}: HTTP {r.status_code}")
            if r.status_code in (429, 500, 503):
                time.sleep(10 * (attempt + 1))  # busy: wait and retry the same model
                continue
            break  # 400/403/404: this model won't work, try the next one
    raise RuntimeError("All Gemini models failed: " + "; ".join(errors[-8:]))
