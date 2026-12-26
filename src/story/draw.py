"""Draws the pictures for a story with a free AI image model.

Usage: python src/story/draw.py story.json out_dir
  1. one reference portrait per character (so they look the same in every shot)
  2. every shot in every scene, passing the portraits of the characters in it as reference images
Writes out_dir/char_<id>.png, out_dir/shot_<scene>_<n>.png and out_dir/shots.json.

Provider: Cloudflare Workers AI, FLUX.2 [klein] 4B (free daily allowance), needs CF_ACCOUNT_ID + CF_API_TOKEN.
Backup: Pollinations (no account, lower quality). A shot that still fails reuses the scene's other shot or the
previous picture, so one bad request never stops the video.
"""
import base64
import io
import json
import os
import sys
import time
import urllib.parse
from pathlib import Path

import requests
from PIL import Image

STYLE = ("Roblox animation style 3D render, blocky Roblox avatar characters with smooth plastic look, expressive "
         "cartoon faces, vibrant saturated colors, soft cinematic lighting, depth of field, highly detailed "
         "Roblox game world, clean composition, vertical 9:16 frame, no text, no watermark")
CHAR_STYLE = ("Roblox avatar character portrait, full body, front view, standing, friendly neutral face, plain soft "
              "grey studio background, polished 3D render, vibrant colors, no text")
W, H = 864, 1536          # ~1.3 MP: sharp enough after upscaling, cheap enough for ~40 pictures a day
MODEL = "@cf/black-forest-labs/flux-2-klein-4b"


def cf_image(prompt, width, height, refs=(), seed=None):
    acc, tok = os.environ.get("CF_ACCOUNT_ID"), os.environ.get("CF_API_TOKEN")
    if not acc or not tok:
        raise RuntimeError("Cloudflare not connected")
    files = {"prompt": (None, prompt), "width": (None, str(width)), "height": (None, str(height))}
    if seed is not None:
        files["seed"] = (None, str(seed))
    for i, r in enumerate(list(refs)[:4]):
        files[f"input_image_{i}"] = (f"ref{i}.png", r, "image/png")
    url = f"https://api.cloudflare.com/client/v4/accounts/{acc}/ai/run/{MODEL}"
    resp = requests.post(url, headers={"Authorization": f"Bearer {tok}"}, files=files, timeout=120)
    if resp.status_code != 200:
        raise RuntimeError(f"Cloudflare {resp.status_code}: {resp.text[:200]}")
    if resp.headers.get("content-type", "").startswith("image/"):
        data = resp.content
    else:
        j = resp.json()
        img = (j.get("result") or {}).get("image") if isinstance(j, dict) else None
        if not img:
            raise RuntimeError(f"Cloudflare gave no image: {str(j)[:200]}")
        data = base64.b64decode(img)
    return Image.open(io.BytesIO(data)).convert("RGB")


def pollinations_image(prompt, width, height, seed=None):
    q = urllib.parse.quote(prompt[:900])
    url = (f"https://image.pollinations.ai/prompt/{q}?width={width}&height={height}&nologo=true&model=flux"
           + (f"&seed={seed}" if seed is not None else ""))
    resp = requests.get(url, timeout=180)
    if resp.status_code != 200 or not resp.headers.get("content-type", "").startswith("image/"):
        raise RuntimeError(f"Pollinations {resp.status_code}")
    return Image.open(io.BytesIO(resp.content)).convert("RGB")


def make(prompt, width, height, refs=(), seed=None, tries=3):
    last = None
    for attempt in range(tries):
        try:
            return cf_image(prompt, width, height, refs, None if seed is None else seed + attempt * 7919), "cloudflare"
        except Exception as e:
            last = e
            print(f"  cloudflare try {attempt + 1} failed: {e}", flush=True)
            if "Cloudflare not connected" in str(e) or "429" in str(e) and attempt:
                break
            time.sleep(4 * (attempt + 1))
    for attempt in range(2):
        try:
            time.sleep(16)  # anonymous limit: about one picture every 15 seconds
            return pollinations_image(prompt, width, height, seed), "pollinations"
        except Exception as e:
            last = e
            print(f"  backup try {attempt + 1} failed: {e}", flush=True)
    raise RuntimeError(f"no picture: {last}")


def png_bytes(img, max_side=480):
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)  # reference pictures must be under 512x512
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


def char_desc(c):
    acc = f", wearing {c['accessory']}" if c.get("accessory") else ""
    return c.get("look") or f"{c['name']}, {c.get('hair_style', 'short')} hair, colored shirt {c['shirt']}{acc}"


BG_STYLE = ("Roblox game world environment, polished 3D render, vibrant saturated colors, soft cinematic lighting, "
            "highly detailed, empty scene with NO people and NO characters, eye-level camera at standing height, "
            "horizon near the middle, clear open floor in the lower half where characters can stand, vertical 9:16, "
            "no text, no watermark")
PLACES = {
    "street": "a sunny suburban street with colorful blocky houses, sidewalk and road",
    "house": "a cozy living room with a sofa, TV and warm lamps",
    "school": "a bright school hallway with lockers and windows",
    "classroom": "a school classroom with desks and a chalkboard",
    "park": "a green park with trees, a path and benches",
    "shop": "a small colorful shop interior with shelves and a counter",
    "bedroom": "a kid's bedroom with a bed, posters and toys",
    "hospital": "a clean hospital room with a bed and soft light",
    "city_night": "a city street at night with glowing windows and street lamps",
    "baseplate": "a classic green studded baseplate world with a few simple blocks and blue sky",
    "beach": "a sunny beach with sand, sea and a red umbrella",
    "office": "a modern office with desks, computers and big windows",
    "castle": "a grand castle courtyard with stone towers and flags",
    "space": "the surface of a small planet in outer space with stars and a big moon",
    "forest": "a magical forest with tall trees and soft light rays",
    "kitchen": "a bright home kitchen with a table, fridge and counters",
}


def backgrounds(story, out):
    """One empty AI-drawn location per (setting, time of day); scenes in the same place share it."""
    seed = abs(hash(story.get("rule", ""))) % 100000
    mood = {"funny": "cheerful", "wholesome": "warm and soft", "emotional": "gentle, slightly moody",
            "eerie": "mysterious, slightly dark"}.get(story.get("mood"), "cheerful")
    plates, shots, used, failed = {}, [], {"cloudflare": 0, "pollinations": 0}, 0
    for i, sc in enumerate(story["scenes"]):
        night = sc.get("effect") == "night" or sc.get("setting") == "city_night"
        key = (sc.get("setting", "street"), night)
        if key not in plates:
            p = out / f"bg_{len(plates):02d}.png"
            if not p.exists():
                place = PLACES.get(key[0], PLACES["street"])
                prompt = f"{BG_STYLE}. {place}{', at night' if night else ''}. Mood: {mood}."
                try:
                    img, src = make(prompt, W, H, seed=seed + len(plates))
                    img.save(p)
                    used[src] += 1
                except Exception as e:
                    failed += 1
                    print(f"background for {key} failed: {e}", flush=True)
                    p = None
            plates[key] = p
        p = plates[key]
        if p is not None:
            shots.append({"scene": i, "n": 0, "file": p.name, "move": "push_in"})
        print(f"scene {i}: background {p.name if p else 'MISSING'}", flush=True)
    (out / "shots.json").write_text(json.dumps({"shots": shots, "providers": used, "failed": failed}, indent=2))
    if not shots or failed > len(plates) / 2:
        raise SystemExit("too many backgrounds failed")
    if len({s["scene"] for s in shots}) < len(story["scenes"]):  # fill gaps with the nearest background
        have = {s["scene"]: s for s in shots}
        for i in range(len(story["scenes"])):
            if i not in have:
                near = min(have, key=lambda k: abs(k - i))
                shots.append(dict(have[near], scene=i))
        (out / "shots.json").write_text(json.dumps({"shots": sorted(shots, key=lambda s: s["scene"]),
                                                    "providers": used, "failed": failed}, indent=2))


def main():
    story = json.loads(Path(sys.argv[1]).read_text())
    if "--backgrounds" in sys.argv:
        out = Path(sys.argv[2])
        out.mkdir(parents=True, exist_ok=True)
        return backgrounds(story, out)
    out = Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    seed = abs(hash(story.get("rule", ""))) % 100000
    chars = {c["id"]: c for c in story.get("characters", [])}
    refs, used = {}, {"cloudflare": 0, "pollinations": 0}

    for cid, c in chars.items():
        p = out / f"char_{cid}.png"
        if not p.exists():
            try:
                img, src = make(f"{CHAR_STYLE}. {c['name']}: {char_desc(c)}", 512, 512, seed=seed)
                img.save(p)
                used[src] += 1
            except Exception as e:
                print(f"portrait for {cid} failed ({e}); shots will use text only", flush=True)
                continue
        refs[cid] = png_bytes(Image.open(p))

    shots, last_ok, failed = [], None, 0
    for i, sc in enumerate(story["scenes"]):
        plan = sc.get("shots") or [{"image": sc["narration"], "who": [a["id"] for a in sc.get("actors", [])],
                                    "move": "push_in"}]
        for j, sh in enumerate(plan):
            p = out / f"shot_{i:02d}_{j}.png"
            who = [w for w in sh.get("who", []) if w in chars][:3]
            cast = "; ".join(f"{chars[w]['name']} = {char_desc(chars[w])}" for w in who)
            prompt = f"{STYLE}. {sh['image']}" + (f" Characters: {cast}." if cast else "")
            if len(who) == 1 and who[0] in refs:
                prompt += " Keep the character exactly like the reference image."
            elif len(who) > 1:
                prompt += " Keep each character exactly like their reference image, in the order listed."
            if not p.exists():
                try:
                    img, src = make(prompt, W, H, [refs[w] for w in who if w in refs], seed + i * 10 + j)
                    img.save(p)
                    used[src] += 1
                except Exception as e:
                    failed += 1
                    print(f"shot {i}.{j} failed: {e}", flush=True)
                    if last_ok is None:
                        continue
                    Image.open(last_ok).save(p)
            last_ok = p
            shots.append({"scene": i, "n": j, "file": p.name, "move": sh.get("move", "push_in")})
        print(f"scene {i}: {len(plan)} shot(s) drawn", flush=True)

    total = len(shots)
    (out / "shots.json").write_text(json.dumps({"shots": shots, "providers": used, "failed": failed}, indent=2))
    print(f"pictures: {used}, failed {failed}/{total}", flush=True)
    covered = {s["scene"] for s in shots}
    if total == 0 or failed > total / 2 or len(covered) < len(story["scenes"]):
        raise SystemExit("too many pictures failed")


if __name__ == "__main__":
    main()
