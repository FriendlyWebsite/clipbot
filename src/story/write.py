"""Write one new "In this world..." story with Gemini, in the exact shape the animator can draw.

Usage: python src/story/write.py out/story.json
Reads stories_state.json (past rules) so ideas never repeat.
"""
import json
import os
import random
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from gem import call_gemini  # noqa: E402
import animate_vocab as V  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent.parent
STATE = ROOT / "stories_state.json"

SKINS = ["#f5cda0", "#e0ac69", "#c68642", "#8d5524", "#f2c7a5", "#ffdbac"]
COLORS = ["#ef4444", "#3b82f6", "#22c55e", "#a855f7", "#f97316", "#eab308", "#ec4899", "#14b8a6", "#111827",
          "#ffffff", "#64748b", "#0ea5e9"]
SEEDS = ["a strange rule about emotions", "a rule about money or prices", "a rule about time",
         "a rule about lies and truth", "a rule about school", "a rule about families", "a rule about friendship",
         "a rule about birthdays", "a rule about video games", "a rule about pets", "a rule about sleep and dreams",
         "a rule about food", "a rule about kindness", "a rule about numbers above people's heads",
         "a rule about colors", "a rule about height or size", "a rule about voices", "a rule about wishes",
         "a rule about shadows", "a rule about phones", "a rule about homework", "a rule about weather",
         "a rule about memories", "a rule about siblings", "a rule about best friends", "a rule about sports",
         "a rule about lunch at school", "a rule about bullies", "a rule about grades"]


def trending(limit=15):
    """Most-viewed "In this world" Shorts from the last 2 weeks on YouTube, as inspiration (titles + views).
    Uses the YouTube login already saved in GitHub secrets; returns [] if it can't (the story still gets written)."""
    import urllib.parse
    import urllib.request
    from datetime import datetime, timedelta, timezone
    cid, sec = os.environ.get("YT_CLIENT_ID"), os.environ.get("YT_CLIENT_SECRET")
    tok = os.environ.get("YT_STORY_REFRESH_TOKEN") or os.environ.get("YT_REFRESH_TOKEN")
    if not (cid and sec and tok):
        return []
    try:
        body = urllib.parse.urlencode({"client_id": cid, "client_secret": sec, "refresh_token": tok,
                                       "grant_type": "refresh_token"}).encode()
        access = json.load(urllib.request.urlopen("https://oauth2.googleapis.com/token", body, timeout=20))["access_token"]
        hdr = {"Authorization": "Bearer " + access}

        def get(path, **q):
            url = "https://www.googleapis.com/youtube/v3/" + path + "?" + urllib.parse.urlencode(q)
            return json.load(urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=20))
        since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%dT%H:%M:%SZ")
        found = get("search", part="snippet", q='"in this world" roblox story', type="video",
                    videoDuration="short", order="viewCount", publishedAfter=since, maxResults=40,
                    relevanceLanguage="en")
        ids = [it["id"]["videoId"] for it in found.get("items", []) if it.get("id", {}).get("videoId")]
        if not ids:
            return []
        stats = get("videos", part="snippet,statistics", id=",".join(ids))
        rows = [(int(it["statistics"].get("viewCount", 0) or 0), it["snippet"]["title"]) for it in stats.get("items", [])]
        rows.sort(reverse=True)
        return [f"{t} ({v:,} views)" for v, t in rows[:limit]]
    except Exception as e:
        print("trend check skipped:", e, flush=True)
        return []


def load_state():
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return {"stories": []}


# words every "In this world..." rule shares; they must not make two different ideas look the same
STOP = {"this", "world", "every", "time", "times", "your", "yours", "when", "whenever", "that", "they", "them",
        "their", "with", "from", "have", "has", "into", "turns", "turn", "gets", "get", "will", "would", "what",
        "where", "which", "there", "then", "than", "just", "only", "each", "someone", "something", "people",
        "person", "everyone", "anyone", "makes", "make", "becomes", "become", "starts", "start", "part", "story",
        "you", "the", "and", "are", "for", "can", "his", "her", "its", "one", "has", "was", "not", "but", "all",
        "out", "who", "how", "why", "any", "way", "own", "new", "day", "off", "too", "now", "see", "let", "yes"}


def _stem(w):
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("sses", "xes", "zes", "ches", "shes")):
        return w[:-2]
    for end in ("ing", "ed", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[:-len(end)]
    return w


def words(t):
    return {_stem(w) for w in re.findall(r"[a-z]+", (t or "").lower()) if len(w) >= 3 and w not in STOP}


def too_similar(rule, past):
    """Same idea = at least 2 shared key words AND most of the shorter one's key words."""
    A = words(rule)
    for p in past:
        B = words(p)
        shared = len(A & B)
        if A and B and shared >= 2 and shared / min(len(A), len(B)) >= 0.6:
            return p
    return None


def prompt(past, seed, guidance, trends=()):
    return f"""You write viral YouTube Shorts in the "In this world..." Roblox animation trend. A narrator states one
strange rule about the world in the very first line, then a short story shows what that rule does to one main
character, ending with an emotional or surprising twist that makes people rewatch or comment.

WHO WATCHES: kids and teens (about 9-17) scrolling the Shorts feed, mostly in the US. Pick worlds from THEIR life:
school, homework, grades, friends, crushes-free friendship drama, siblings, parents, pets, birthdays, video games,
sports, lunch, sleepovers, phones. Avoid adult worlds (offices, bosses, jobs, taxes, bills, marriage) - those
stories got far fewer views on this channel. The main character is a kid or teen.

What makes these go viral:
- First line = the rule, instantly clear and intriguing ("In this world, every lie you tell puts a brick on your head.").
- One relatable main character with a goal or problem; stakes rise quickly; a twist in the last 1-2 lines
  (wholesome, sad-then-happy, or shocking). No slow setup. Every sentence moves the story.
- Simple words a 12-year-old understands. Present tense or simple past. 9-12 scenes, 110-150 words in total
  (about 50 seconds when read aloud). Each scene's narration is 1-2 short sentences.
- A COMPLETE story with a proper ending, in this shape:
  1. scene 1: the rule.  2. setup: who the main character is and what they want or fear.
  3. trouble: the rule causes a problem that gets worse.  4. climax: the hardest moment, the character makes a choice.
  5. twist + resolution: what the choice leads to, and how the problem is finally solved or changed.
  6. LAST scene: a closing line that ties back to the rule and leaves the viewer with a feeling (warm, funny,
     bittersweet or chilling). The last line must sound like an ending, never like "to be continued", a cliffhanger
     or an open question. A viewer must be able to say exactly how it ended.
- Family-friendly: no violence, gore, weapons, romance, swearing, or real people/brands. Nothing a kid could copy
  and get hurt (swallowing objects, fire, heights, choking, medicine, self-harm), even as magic.
- Original: not a copy of a famous story or an existing video.

Idea direction for today (use it loosely): {seed}.
{("What has worked on this channel: " + guidance) if guidance else ""}
{("Hot right now on YouTube in this trend (study WHY they hook people - the kind of rule, the emotion, the twist - "
  "but NEVER copy their rule, plot or title; yours must be a fresh idea): " + json.dumps(list(trends))) if trends else ""}
Never boring: the rule must make people think "wait, what?" in the first 2 seconds; something must change or get
worse in every scene; at least one moment that surprises; the twist must be one the viewer did not see coming but
makes total sense with the rule; avoid the obvious first idea - pick the second or third, more surprising one.
Do NOT reuse any of these past rules or close variations: {json.dumps(past[-60:])}

The animator can ONLY draw what is listed here, so every scene must use these exact values:
- setting: {sorted(V.SETTINGS)}
- shot: ["wide","medium","closeup","low","overhead","two_shot"] (vary them; closeup for emotional moments)
- actors: 1-3 per scene, each {{"id", "action", "emotion", "pos", "facing"}}
  action: {sorted(V.ACTIONS)}
  emotion: {sorted(V.EMOTIONS)}
  pos: ["left","center","right"]   facing: ["camera","left","right","away","each_other"]
- props (0-3 per scene): {{"type", "on" (an actor id, optional), "pos" ("left"/"center"/"right", optional),
  "count" (1-6), "label" (short text, for sign/label_above/text)}}
  type: {sorted(V.PROPS)}
  Use "label_above" with a short label to show the rule visually (e.g. a number or word floating over a head).
- effect: ["none","shake","zoom","rain","snow","confetti","sparkle","smoke","money","night","flash"]
PICTURE MUST MATCH THE WORDS (viewers notice): the setting is exactly where that sentence happens, and it only
changes when the story moves somewhere (say where: "at home", "in the kitchen", "at school"). Every object the
narration names that is in the props list MUST be a prop in that scene (a mirror, a clock, a phone, a computer...).
Pick the action that shows what the sentence says (typing = "sit" with a "computer" prop; looking in the mirror =
a "mirror" prop next to them). Use "shocked"/"scared" only for real shocks, at most twice per story; otherwise show
feelings with the face (emotion) and calm actions (talk, think, idle, walk). Only one actor walks at a time.
- characters: 2-4, each {{"id" (lowercase), "name", "skin" (hex), "shirt" (hex), "pants" (hex), "hair" (hex),
  "hair_style" (short/long/cap/spiky/bun/none), "accessory" (none/crown/glasses/halo/horns), "size" (0.7-1.3),
  "look": "fixed visual description used for EVERY picture of them, e.g. 'boy avatar, messy black hair, red hoodie,
  blue jeans, white sneakers'"}}

SHORTS CRAFT (follow exactly):
- One thought: the whole story proves ONE idea about the rule. If you have two ideas, keep the one you can SHOW.
- First 2 seconds: the first scene SHOWS the rule's effect at once (the number over a head, the rain over a crying
  kid...) and the first sentence works without any greeting or "hey guys". Also give "hook": the on-screen text for
  the first 2 seconds, 2-6 words, readable with the sound off (e.g. "TEARS MAKE IT RAIN").
- Count words: people hear about 2.5 words per second. Cut words, never cut the story's pauses.
- A new scene only when there is something NEW to see (not every sentence).
- The last scene's picture echoes the first scene (same place or same visual), so the loop feels complete and people
  rewatch. Stop as soon as the thought is complete.

PICTURES: every scene also has "shots": 1-3 camera shots that an AI image model will draw in a polished Roblox 3D
style, cut together with camera movement. Make them cinematic and varied (close-ups on faces for emotion, wide
establishing shots, over-the-shoulder, low angle for power, high angle for weakness, reaction shots). Each shot:
{{"image": "one vivid sentence: who (by name), doing what, with what facial expression, where, camera angle, lighting
mood. Show the rule visually (the bricks, the numbers, the glow...)", "who": [actor ids in the picture, max 3],
"move": "push_in|pull_out|pan_left|pan_right|tilt_up|tilt_down|punch|shake"}}. Use "punch" or "shake" for shocks
and the twist; slow "push_in" for emotional moments. Around 20-24 shots in the whole story.

Return ONLY JSON:
{{"rule": "In this world, ...", "hook": "2-6 word on-screen text", "ending": "one sentence: how the story ends and why it is satisfying", "title": "In This World, <short hook> <one emoji>" (max 60 chars, no hashtags),
 "description": "one sentence teaser + question for comments", "mood": "funny|emotional|eerie|wholesome",
 "characters": [...],
 "scenes": [{{"narration": "...", "setting": "...", "shot": "...", "focus": "<actor id>", "actors": [...],
   "props": [...], "effect": "...", "shots": [...]}}]}}
The first scene's narration must be exactly the rule sentence."""


PLACE_WORDS = [  # narration words -> the set that must be on screen (the last one named wins)
    (r"\bkitchen", "kitchen"), (r"\bbedroom|\b(his|her|my|their) bed\b|\bin bed\b", "bedroom"),
    (r"\bclassroom|\bclass\b|\bteacher", "classroom"), (r"\bschool", "school"),
    (r"\bhospital|\bdoctor|\bnurse", "hospital"), (r"\boffice|\bboss\b|\bdesk\b|\bco-?workers?\b", "office"),
    (r"\bshop\b|\bstore\b|\bmarket\b|\bbakery", "shop"), (r"\bpark\b|\bplayground", "park"),
    (r"\bbeach|\bocean\b|\bthe sea\b|\bsand\b", "beach"), (r"\bforest|\bwoods\b|\bjungle", "forest"),
    (r"\bcastle|\bking\b|\bqueen\b|\bprincess|\bprince\b", "castle"),
    (r"\bspace\b|\bplanet|\brocket|\bastronaut", "space"),
    (r"\bstreet|\broad\b|\bsidewalk|\bbus stop|\bcrosswalk", "street"),
    (r"\bat home\b|\bhome\b|\bliving room|\bhouse\b|\bsofa\b|\bcouch\b", "house"),
]
PROP_WORDS = [  # narration words -> the object that must be visible ("hand" props go to the main actor)
    (r"\bmirror", "mirror", False), (r"\bclock|\bcountdown|\btimer\b", "clock", False),
    (r"\bphone\b|\bsmartphone", "phone", True),
    (r"\bcomputer|\blaptop|\bkeyboard|\btyp(e|es|ed|ing)\b", "computer", True),
    (r"\bbooks?\b|\bdiary\b|\bnotebook", "book", True), (r"\bballs?\b", "ball", False),
    (r"\bflowers?\b", "flower", True), (r"\bbackpack|\bschool ?bag|\bbag\b", "bag", True),
    (r"\bstones?\b|\brocks?\b|\bpebbles?\b", "stone", False), (r"\bcake\b", "cake", False),
    (r"\bgifts?\b|\bpresents?\b", "gift", False), (r"\bcoins?\b", "coin", False), (r"\bcar\b", "car", False),
    (r"\bghosts?\b", "ghost", False), (r"\bcrown\b", "crown", False), (r"\bboxe?s?\b", "box", False),
    (r"\beggs?\b", "egg", False), (r"\bbricks?\b", "brick", False), (r"\bportal\b", "portal", False),
]
INDOOR = {"house", "bedroom", "kitchen", "classroom", "school", "hospital", "office", "shop"}


def match_picture_to_words(scenes, chars):
    """Fix scenes whose picture doesn't match the sentence: wrong place, missing objects, too many shock poses."""
    prev = None
    shocks = {}
    for sc in scenes:
        text = sc["narration"].lower()
        hits = [(m.end(), st) for pat, st in PLACE_WORDS for m in re.finditer(pat, text)]
        place = max(hits)[1] if hits else None  # the last place named is where they end up
        if place and place in V.SETTINGS:
            sc["setting"] = place
        elif prev and sc["setting"] != prev:  # the story didn't say it moved: stay where we were
            sc["setting"] = prev
        prev = sc["setting"]
        have = {p["type"] for p in sc["props"]}
        main = sc.get("focus") or (sc["actors"][0]["id"] if sc["actors"] else None)
        for pat, typ, in_hand in PROP_WORDS:
            if typ in have or len(sc["props"]) >= 3 or typ not in V.PROPS or not re.search(pat, text):
                continue
            sc["props"].append({"type": typ, "on": main if in_hand else None, "pos": "right", "count": 1,
                                "label": ""})
            have.add(typ)
            if typ == "computer" and sc["actors"] and sc["actors"][0]["action"] in ("idle", "talk", "shocked"):
                sc["actors"][0]["action"] = "sit"
        if sc["effect"] == "night" and sc["setting"] in INDOOR and \
                not re.search(r"\b(night|dark|midnight|moon|sleep|asleep|bed|lights? out)\b", text):
            sc["effect"] = "none"  # don't plunge a normal indoor moment into darkness
        for a in sc["actors"]:  # arms-up shock poses lose their punch if used all the time
            if a["action"] in ("shocked", "scared"):
                shocks[a["id"]] = shocks.get(a["id"], 0) + 1
                if shocks[a["id"]] > 2:
                    a["action"] = "idle"


def clean(story):
    """Force everything into values the animator understands."""
    chars = []
    for i, c in enumerate(story.get("characters", [])[:4]):
        if not isinstance(c, dict):
            continue
        cid = re.sub(r"[^a-z0-9]", "", str(c.get("id") or c.get("name") or f"c{i}").lower())[:12] or f"c{i}"
        chars.append({
            "id": cid, "name": str(c.get("name") or cid.title())[:20],
            "skin": c.get("skin") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get("skin"))) else random.choice(SKINS),
            "shirt": c.get("shirt") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get("shirt"))) else random.choice(COLORS),
            "pants": c.get("pants") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get("pants"))) else "#1f2937",
            "hair": c.get("hair") if re.fullmatch(r"#[0-9a-fA-F]{6}", str(c.get("hair"))) else "#2b1a0e",
            "hair_style": c.get("hair_style") if c.get("hair_style") in ("short", "long", "cap", "spiky", "bun", "none") else "short",
            "accessory": c.get("accessory") if c.get("accessory") in ("crown", "glasses", "halo", "horns") else None,
            "look": re.sub(r"\s+", " ", str(c.get("look") or ""))[:160],
            "size": max(0.7, min(1.3, float(c.get("size") or 1.0))) if str(c.get("size", "1")).replace(".", "", 1).isdigit() else 1.0,
        })
    ids = {c["id"] for c in chars}
    id_map = {}
    for c, n in zip([x for x in story.get("characters", []) if isinstance(x, dict)], chars):
        for k in (c.get("id"), c.get("name"), n["id"]):  # match actors by id or by name
            if k:
                id_map[re.sub(r"[^a-z0-9]", "", str(k).lower())] = n["id"]
    scenes = []
    for s in story.get("scenes", [])[:14]:
        if not isinstance(s, dict) or not str(s.get("narration", "")).strip():
            continue
        actors = []
        for a in s.get("actors", [])[:3]:
            if not isinstance(a, dict):
                continue
            aid = id_map.get(re.sub(r"[^a-z0-9]", "", str(a.get("id", "")).lower()), "")
            if aid not in ids:
                continue
            actors.append({"id": aid,
                           "action": a.get("action") if a.get("action") in V.ACTIONS else "idle",
                           "emotion": a.get("emotion") if a.get("emotion") in V.EMOTIONS else "neutral",
                           "pos": a.get("pos") if a.get("pos") in ("left", "center", "right") else None,
                           "facing": a.get("facing") if a.get("facing") in ("camera", "left", "right", "away", "each_other") else "camera"})
        if not actors and chars:
            actors = [{"id": chars[0]["id"], "action": "idle", "emotion": "neutral", "pos": "center", "facing": "camera"}]
        props = []
        for p in s.get("props", [])[:3]:
            if isinstance(p, dict) and p.get("type") in V.PROPS:
                on = id_map.get(re.sub(r"[^a-z0-9]", "", str(p.get("on", "")).lower()))
                props.append({"type": p["type"], "on": on if on in ids else None,
                              "pos": p.get("pos") if p.get("pos") in ("left", "center", "right") else "center",
                              "count": max(1, min(6, int(p.get("count") or 1))) if str(p.get("count", 1)).isdigit() else 1,
                              "label": str(p.get("label") or "")[:24]})
        focus = id_map.get(re.sub(r"[^a-z0-9]", "", str(s.get("focus", "")).lower()))
        shots = []
        for sh in (s.get("shots") or [])[:3]:
            if not isinstance(sh, dict) or not str(sh.get("image", "")).strip():
                continue
            who = [id_map.get(re.sub(r"[^a-z0-9]", "", str(w).lower())) for w in (sh.get("who") or [])]
            shots.append({"image": re.sub(r"\s+", " ", str(sh["image"])).strip()[:400],
                          "who": [w for w in who if w in ids][:3],
                          "move": sh.get("move") if sh.get("move") in MOVES else random.choice(["push_in", "pan_left", "pan_right"])})
        scenes.append({
            "shots": shots,
            "narration": re.sub(r"\s+", " ", str(s["narration"])).strip()[:220],
            "setting": s.get("setting") if s.get("setting") in V.SETTINGS else "street",
            "shot": s.get("shot") if s.get("shot") in ("wide", "medium", "closeup", "low", "overhead", "two_shot") else "medium",
            "focus": focus if focus in ids else None,
            "actors": actors, "props": props,
            "effect": s.get("effect") if s.get("effect") in V.EFFECTS else "none",
        })
        if scenes[-1]["effect"] == "none" and re.search(r"\b(night|dark|midnight|moon|moonlight)\b",
                                                         scenes[-1]["narration"], re.I):
            scenes[-1]["effect"] = "night"  # the picture must match the words
    match_picture_to_words(scenes, chars)
    rule = re.sub(r"\s+", " ", str(story.get("rule", ""))).strip()
    if scenes and rule and not scenes[0]["narration"].lower().startswith("in this world"):
        scenes[0]["narration"] = rule
    title = re.sub(r"#\w+", "", str(story.get("title", ""))).strip()[:70] or rule[:60]
    hook = re.sub(r"[^\w '!?,.-]", "", str(story.get("hook") or "")).strip()
    hook = " ".join(hook.split()[:6])
    return {"rule": rule, "hook": hook, "title": title, "description": str(story.get("description", ""))[:300],
            "mood": story.get("mood") if story.get("mood") in ("funny", "emotional", "eerie", "wholesome") else "emotional",
            "ending": str(story.get("ending", ""))[:300], "characters": chars, "scenes": scenes}


def valid(story):
    n_words = sum(len(s["narration"].split()) for s in story["scenes"])
    return (story["rule"].lower().startswith("in this world") and len(story["characters"]) >= 1
            and 6 <= len(story["scenes"]) <= 14 and 70 <= n_words <= 190)


MOVES = ("push_in", "pull_out", "pan_left", "pan_right", "tilt_up", "tilt_down", "punch", "shake")
BAD_ENDINGS = ("to be continued", "part 2", "what will", "what happens next", "find out", "stay tuned", "?")


def plan_shots(key, story):
    """Second pass, used when the writer skipped the picture plan: a 'director' designs 2 shots per scene
    and a fixed look for each character, so the image model gets vivid, varied, consistent prompts."""
    total = sum(len(s.get("shots") or []) for s in story["scenes"])
    looks_ok = all(c.get("look") for c in story["characters"])
    if total >= 1.7 * len(story["scenes"]) and looks_ok:
        return story
    keep_writer = total >= 1.7 * len(story["scenes"])   # only the looks are missing
    cast = [{"id": c["id"], "name": c["name"], "look": c.get("look", "")} for c in story["characters"]]
    lines = [{"n": i + 1, "narration": s["narration"], "setting": s["setting"],
              "actors": [{"id": a["id"], "emotion": a["emotion"], "action": a["action"]} for a in s["actors"]]}
             for i, s in enumerate(story["scenes"])]
    ask = f"""You are the director of a 50-second Roblox-style animated YouTube Short. Plan the pictures.
Characters: {json.dumps(cast)}
Scenes: {json.dumps(lines)}

Return ONLY JSON: {{"looks": {{"<character id>": "fixed visual description used in every picture: avatar type, hair,
clothes with colors, accessories"}}, "scenes": [{{"shots": [{{"image": "one vivid sentence: who (by name), doing
what, facial expression, where, camera angle, lighting mood; show the story's strange rule visually", "who":
["<character id>", ...], "move": "push_in|pull_out|pan_left|pan_right|tilt_up|tilt_down|punch|shake"}}]}}]}}
Rules: one entry per scene in the same order; 2 shots per scene (1 if the line is very short); vary angles
(wide establishing, close-up on faces for emotion, over-the-shoulder, low angle, high angle, reaction shot);
"punch"/"shake" for shocks and the twist, slow "push_in" for emotional moments, "pull_out" for the final shot.
Family-friendly, no text in the pictures."""
    try:
        r = json.loads(call_gemini(key, ask, 0.7))
        if isinstance(r, list):
            r = r[0] if r else {}
    except Exception as e:
        print("shot planning failed:", e, flush=True)
        return story
    ids = {c["id"] for c in story["characters"]}
    by_name = {re.sub(r"[^a-z0-9]", "", c["name"].lower()): c["id"] for c in story["characters"]}
    by_name.update({c: c for c in ids})
    for c in story["characters"]:
        look = (r.get("looks") or {}).get(c["id"]) or (r.get("looks") or {}).get(c["name"])
        if look and not c.get("look"):
            c["look"] = re.sub(r"\s+", " ", str(look))[:160]
    planned = r.get("scenes") or []
    for s, p in zip(story["scenes"], planned):
        if not isinstance(p, dict) or (keep_writer and s.get("shots")):
            continue
        shots = []
        for sh in (p.get("shots") or [])[:3]:
            if isinstance(sh, dict) and str(sh.get("image", "")).strip():
                who = [by_name.get(re.sub(r"[^a-z0-9]", "", str(w).lower())) for w in (sh.get("who") or [])]
                shots.append({"image": re.sub(r"\s+", " ", str(sh["image"])).strip()[:400],
                              "who": [w for w in who if w in ids][:3],
                              "move": sh.get("move") if sh.get("move") in MOVES else "push_in"})
        if len(shots) >= len(s.get("shots") or []):
            s["shots"] = shots
    n = sum(len(s.get("shots") or []) for s in story["scenes"])
    print(f"director planned {n} shots", flush=True)
    return story


def ending_ok(key, story):
    """Two checks that the story really ends: a quick text rule, then Gemini acting as a strict editor."""
    last = story["scenes"][-1]["narration"].strip().lower() if story["scenes"] else ""
    if not last or any(b in last for b in BAD_ENDINGS):
        return False, "last line is a cliffhanger or question"
    text = "\n".join(f"{i + 1}. {s['narration']}" for i, s in enumerate(story["scenes"]))
    ask = f"""You are a strict story editor for 50-second YouTube Shorts. Read this story:
{text}

Answer ONLY JSON {{"complete": true/false, "score": 1-10, "hook": 1-10, "boring": true/false, "reason": "short"}}.
complete = true only if: the main problem from the start is clearly resolved, the twist makes sense with the rule,
the last line clearly closes the story (no cliffhanger, no open question, nothing left hanging), and a viewer would
feel satisfied. score = how gripping and satisfying the whole story is. hook = how strongly the first line makes a
scrolling viewer stop and watch. boring = true if it is predictable, slow, or has a twist people would guess early.
Be harsh: most stories are a 5 or 6."""
    try:
        r = json.loads(call_gemini(key, ask, 0.2))
        if isinstance(r, list):
            r = r[0] if r else {}
        ok = (bool(r.get("complete")) and int(r.get("score", 0)) >= 7 and int(r.get("hook", 7)) >= 7
              and not r.get("boring"))
        return ok, f"score {r.get('score')}, hook {r.get('hook')}, boring {r.get('boring')}: {r.get('reason', '')}"
    except Exception as e:  # if the editor check itself fails, trust the text rule above
        print("ending check unavailable:", e, flush=True)
        return True, "editor check skipped"


PARTS = 2


def series_prompt(past, seed, guidance, trends):
    """Same rules as one story, but told as a 2-part series so viewers come back for the next part."""
    base = prompt(past, seed, guidance, trends)
    head = base.split("PICTURES:")[0]
    head = head.replace("9-12 scenes, 110-150 words in total\n  (about 50 seconds when read aloud)",
                        "8-11 scenes and 100-140 words PER PART\n  (about 45-50 seconds per part when read aloud)")
    return head + f"""
THIS IS A {PARTS}-PART SERIES (each part is its own Short, posted one day apart). Plan the WHOLE story first, then
split it so each part is satisfying to watch but makes people NEED the next part. (The "proper ending" rules above
apply to the LAST part only; part 1 must end on a cliffhanger.)
- Part 1: scene 1 is exactly the rule. Setup + trouble starts. Last scene = a cliffhanger: a shocking reveal or an
  impossible choice, said as a statement (not a question), e.g. "Then Mia's number hit zero."
- Part 2 (the last part): most viewers of part 2 have NEVER seen part 1 - YouTube shows it to strangers in the
  feed. So scene 1 must hook a stranger in 2 seconds: the rule + the most dramatic current moment, shown
  ("In this world, lies put bricks on your head - and Leo's tower is about to fall."), never a dull summary of what
  already happened. Give part 2 its own "hook" (2-6 words). Things get worse, then the climax, the twist, and a
  COMPLETE, satisfying ending following all the ending rules above (last line must sound like an ending; no
  cliffhanger, no question). The whole story is finished after part 2.
- Same characters (same ids) in every part.

Return ONLY JSON:
{{"rule": "In this world, ...", "hook": "2-6 word on-screen text for part 1", "series_name": "2-4 word name of this story, e.g. 'The Brick Liar'",
 "ending": "one sentence: how part {PARTS} ends and why it is satisfying",
 "title": "In This World, <short hook> <one emoji>" (max 50 chars, no hashtags, no part number),
 "description": "one sentence teaser + question for comments", "mood": "funny|emotional|eerie|wholesome",
 "characters": [...],
 "parts": [{{"hook": "2-6 word on-screen text for this part", "scenes": [{{"narration": "...", "setting": "...", "shot": "...", "focus": "<actor id>", "actors": [...],
   "props": [...], "effect": "..."}}]}}, ... {PARTS} parts in total]}}"""


def split_series(raw):
    """Turn the writer's series JSON into one clean story per part."""
    parts = [p for p in (raw.get("parts") or []) if isinstance(p, dict) and p.get("scenes")]
    if len(parts) != PARTS:
        raise ValueError(f"expected {PARTS} parts, got {len(parts)}")
    name = re.sub(r"[^\w '&-]", "", str(raw.get("series_name") or "")).strip()[:40]
    sid = re.sub(r"[^a-z0-9]+", "-", (name or str(raw.get("rule", ""))[:30]).lower()).strip("-") + "-" + \
        format(random.randrange(16 ** 4), "04x")
    out = []
    for n, p in enumerate(parts, 1):
        one = dict(raw, scenes=p["scenes"])
        if n > 1 and p.get("hook"):  # each part gets its own on-screen hook for strangers in the feed
            one["hook"] = p["hook"]
        one.pop("parts", None)
        st = clean(one)
        if n > 1 and st["scenes"]:  # parts 2+ open with "rule + recap", not exactly the rule
            first = p["scenes"][0] if isinstance(p["scenes"][0], dict) else {}
            st["scenes"][0]["narration"] = re.sub(r"\s+", " ", str(first.get("narration", ""))).strip()[:220] \
                or st["rule"]
        base = re.sub(r"\(?part \d+\)?", "", st["title"], flags=re.I).strip()[:58]
        st.update(title=f"{base} (Part {n})", series=sid, series_name=name or base, part=n, parts=PARTS)
        out.append(st)
    return out


def series_ok(key, parts):
    """Editor pass over the whole series: hooks, cliffhangers, and a real ending in the last part."""
    last = parts[-1]["scenes"][-1]["narration"].strip().lower() if parts[-1]["scenes"] else ""
    if not last or any(b in last for b in BAD_ENDINGS):
        return False, "final part ends on a cliffhanger or question"
    text = "\n\n".join(f"PART {k + 1}:\n" + "\n".join(s["narration"] for s in p["scenes"])
                       for k, p in enumerate(parts))
    ask = f"""You are a strict story editor for a {len(parts)}-part animated YouTube story (each part ~50 seconds). Read it:
{text}

Answer ONLY JSON {{"complete": true/false, "score": 1-10, "hook": 1-10, "cliffhangers": 1-10, "boring": true/false,
"reason": "short"}}.
complete = the final part clearly resolves the main problem, the twist makes sense with the rule, and the last line
closes the story. score = how gripping the whole series is. hook = how strongly part 1's first line stops a scrolling
viewer. cliffhangers = how badly a viewer would want to search for the next part after parts 1 and 2 (each must end
on a strong reveal or impossible choice). boring = predictable, slow, or a twist people would guess early.
Be harsh: most series are a 5 or 6."""
    try:
        r = json.loads(call_gemini(key, ask, 0.2))
        if isinstance(r, list):
            r = r[0] if r else {}
        ok = (bool(r.get("complete")) and int(r.get("score", 0)) >= 7 and int(r.get("hook", 7)) >= 7
              and int(r.get("cliffhangers", 7)) >= 7 and not r.get("boring"))
        return ok, (f"score {r.get('score')}, hook {r.get('hook')}, cliffhangers {r.get('cliffhangers')}, "
                    f"boring {r.get('boring')}: {r.get('reason', '')}")
    except Exception as e:
        print("series check unavailable:", e, flush=True)
        return True, "editor check skipped"


CHAPTERS = 6


def long_prompt(past, seed, guidance, trends):
    """One longer story (about 5 minutes) told in chapters, for the 16:9 long video. Never posted as a Short."""
    head = prompt(past, seed, guidance, trends).split("PICTURES:")[0]
    head = head.replace("9-12 scenes, 110-150 words in total\n  (about 50 seconds when read aloud)",
                        "8-11 scenes and 120-160 words PER CHAPTER\n  (about 55-60 seconds per chapter when read aloud)")
    return head + f"""
THIS IS A LONGER STORY FOR A NORMAL (16:9) YOUTUBE VIDEO, told in EXACTLY {CHAPTERS} CHAPTERS, about 6 minutes in total.
Use at least 4 different settings across the chapters so it never feels stuck in one room.
It is exclusive to the long video, so it must be one of the best ideas you can come up with.
- Chapter 1: scene 1 is exactly the rule. Hook hard and set up the hero, what they want, and the problem.
- Each chapter flows straight into the next (no recaps); every chapter adds a new complication or reveal, and the
  end of each chapter makes people want to keep watching.
- A midpoint twist in chapter 3 or 4, a dark moment in chapter 5, and chapter {CHAPTERS} has the climax and a
  COMPLETE, satisfying ending following all the ending rules above.
- Give every chapter a short punchy title (2-4 words).
- Same characters (same ids) all the way through.

Return ONLY JSON:
{{"rule": "In this world, ...", "ending": "one sentence: how it ends and why it is satisfying",
 "title": "In This World, <short hook> <one emoji>" (max 60 chars, no hashtags),
 "description": "two sentence teaser + question for comments", "mood": "funny|emotional|eerie|wholesome",
 "characters": [...],
 "chapters": [{{"title": "...", "scenes": [{{"narration": "...", "setting": "...", "shot": "...", "focus": "<actor id>",
   "actors": [...], "props": [...], "effect": "..."}}]}}, ... {CHAPTERS} chapters in total]}}"""


def merge_chapters(raw):
    """All chapters become one story; remember where each chapter starts (for title cards and YouTube chapters)."""
    chs = [c for c in (raw.get("chapters") or []) if isinstance(c, dict) and c.get("scenes")]
    if len(chs) < CHAPTERS:
        raise ValueError(f"expected {CHAPTERS} chapters, got {len(chs)}")
    parts = []
    for k, c in enumerate(chs):
        one = dict(raw, scenes=c["scenes"])
        one.pop("chapters", None)
        p = clean(one)
        if k and p["scenes"] and isinstance(c["scenes"][0], dict):  # only chapter 1 opens with the rule
            p["scenes"][0]["narration"] = re.sub(r"\s+", " ", str(c["scenes"][0].get("narration", ""))).strip()[:220] \
                or p["scenes"][0]["narration"]
        parts.append(p)
    story = dict(parts[0])
    story["scenes"], marks = [], []
    for c, p in zip(chs, parts):
        marks.append({"scene": len(story["scenes"]),
                      "title": re.sub(r"\s+", " ", str(c.get("title") or "")).strip()[:40] or f"Chapter {len(marks) + 1}"})
        story["scenes"] += p["scenes"]
    story.update(chapters=marks, long=True)
    return story, parts


def main_long(out, key, state):
    past = [s.get("rule", "") for s in state.get("stories", [])]
    try:
        past += [e.get("rule", "") for e in json.loads((ROOT / "episodes_state.json").read_text()).get("episodes", [])]
    except (OSError, ValueError):
        pass
    trends = trending()
    print(f"{len(trends)} trending stories for inspiration", flush=True)
    last_err = None
    for attempt in range(8):
        seed = random.choice(SEEDS)
        try:
            raw = json.loads(call_gemini(key, long_prompt(past, seed, state.get("guidance", ""), trends), 0.95))
            if isinstance(raw, list):
                raw = raw[0] if raw else {}
            story, parts = merge_chapters(raw if isinstance(raw, dict) else {})
        except Exception as e:
            last_err = e
            print("long story attempt failed:", e, flush=True)
            continue
        dup = too_similar(story["rule"], past) or too_similar(
            story["rule"], [re.sub(r"\(\d[\d,]* views\)$", "", t) for t in trends])
        if dup:
            print(f"too close to another story ({dup}); trying again", flush=True)
            past.append(story["rule"])
            continue
        if len(story["scenes"]) < 40 or sum(len(x["narration"].split()) for x in story["scenes"]) < 600:
            print("too short for a long video; trying again", flush=True)
            continue
        good, why = series_ok(key, parts)
        if not good and attempt < 7:
            print("long story rejected by editor (" + why + "); trying again", flush=True)
            continue
        apply_seo(story, seo(key, story, trends, "long"))
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(story, indent=2, ensure_ascii=False))
        print("rule:", story["rule"], "|", len(story["scenes"]), "scenes in", len(story["chapters"]),
              "chapters | editor:", why, flush=True)
        return
    raise SystemExit(f"could not write a usable long story: {last_err}")


def yt_suggest(words, limit=25):
    """Real searches people type on YouTube (YouTube's own autocomplete), for the given starting words."""
    import urllib.parse
    import urllib.request
    seen, out = set(), []
    for w in words:
        try:
            url = ("https://suggestqueries.google.com/complete/search?client=firefox&ds=yt&hl=en&gl=us&q="
                   + urllib.parse.quote(w))
            data = json.loads(urllib.request.urlopen(url, timeout=10).read().decode("utf-8", "ignore"))
            for q in data[1]:
                if q.lower() not in seen:
                    seen.add(q.lower())
                    out.append(q)
        except Exception:
            continue
    return out[:limit]


def seo(key, story, trends, kind="short"):
    """Search + recommendation metadata: a clickable title with the words people search, a description whose first
    lines carry the keywords, 3 hashtags and ~15 tags. Falls back to safe defaults if the AI call fails."""
    base_tags = ["in this world", "in this world roblox", "roblox animation", "roblox story", "animated story",
                 "story time", "in this world stories"]
    plot = " ".join(s["narration"] for s in story["scenes"])[:1500]
    topic = " ".join(re.sub(r"^in this world,?\s*", "", story["rule"], flags=re.I).split()[:4])
    searches = yt_suggest(["in this world", "in this world roblox", "roblox story", "animated story",
                           "in this world " + topic.split()[0] if topic else "roblox animation", topic])
    print(f"{len(searches)} real YouTube searches found for SEO", flush=True)
    ask = f"""You are a YouTube growth expert for animated "In this world..." Roblox-style story {'Shorts' if kind == 'short' else 'videos'}
(US audience). Write the metadata that makes this video show up in search AND get recommended.
Rule: {story['rule']}
Story: {plot}
Current title: {story['title']}
Popular videos in this niche right now: {json.dumps(list(trends)[:10])}
Real searches people type into YouTube (autocomplete) - use the ones that fit this story, word for word, in the
title/description/tags: {json.dumps(searches)}
The audience is ALL ages (kids, teens and adults who like animated stories), so prefer broad, clean search phrases.

Rules: the title must stay under 60 characters, start with "In This World" or a strong hook, contain 1 emoji, use words
people actually search (what the rule is about), and create curiosity without lying. No clickbait words like "shocking".
The description's first line must repeat the main keywords naturally. Tags: mix exact search phrases (2-4 words)
about this story's topic with niche phrases. Hashtags: 3, the most searched ones for this niche.
Return ONLY JSON {{"title": "...", "description": "2-3 short lines", "tags": ["...15 tags"], "hashtags": ["#a", "#b", "#c"]}}"""
    out = {"title": story["title"], "description": story.get("description", ""), "tags": [], "hashtags":
           ["#inthisworld", "#robloxanimation", "#shorts" if kind == "short" else "#animation"]}
    try:
        r = json.loads(call_gemini(key, ask, 0.6))
        if isinstance(r, list):
            r = r[0] if r else {}
        t = re.sub(r"#\w+", "", str(r.get("title") or "")).strip()
        if 10 <= len(t) <= 70:
            out["title"] = t
        if str(r.get("description") or "").strip():
            out["description"] = str(r["description"]).strip()[:600]
        out["tags"] = [re.sub(r"[<>#,]", "", str(x)).strip()[:40] for x in (r.get("tags") or []) if str(x).strip()][:18]
        tags_h = [h if str(h).startswith("#") else "#" + str(h) for h in (r.get("hashtags") or [])]
        if tags_h:
            out["hashtags"] = [re.sub(r"[^#\w]", "", h)[:30] for h in tags_h][:3]
    except Exception as e:
        print("seo pass skipped:", e, flush=True)
    seen, tags = set(), []
    for x in out["tags"] + base_tags:
        if x.lower() not in seen and sum(len(y) + 1 for y in tags) + len(x) < 480:  # YouTube's 500-char tag limit
            seen.add(x.lower())
            tags.append(x)
    out["tags"] = tags
    return out


def apply_seo(story, s, part=None):
    story["seo"] = dict(s)
    if part:
        story["seo"]["title"] = (re.sub(r"\(?part \d+\)?", "", s["title"], flags=re.I).strip()[:58] + f" (Part {part})")
    story["title"] = story["seo"]["title"]
    return story


def main():
    out = Path(sys.argv[1])
    state = load_state()
    queue = state.get("series_queue") or []
    if queue and os.environ.get("STORY_MODE") != "long" and os.environ.get("STORY_FRESH") != "1":  # the next part of a series that is already running
        story = queue[0]
        try:  # parts written before a fix still get the latest picture-matches-words checks
            match_picture_to_words(story.get("scenes", []), story.get("characters", []))
        except Exception as e:
            print("picture check skipped:", e, flush=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(story, indent=2, ensure_ascii=False))
        print(f"next part: {story['title']}", flush=True)
        return
    key = os.environ["GEMINI_API_KEY"]
    if os.environ.get("STORY_MODE") == "long":
        return main_long(out, key, state)
    if os.environ.get("STORY_SERIES", "1") == "1" and os.environ.get("STORY_STYLE") != "pictures":
        return main_series(out, key, state)
    main_single(out, key, state)


def main_series(out, key, state):
    past = [s.get("rule", "") for s in state.get("stories", [])]
    guidance = state.get("guidance", "")
    trends = trending()
    print(f"{len(trends)} trending stories for inspiration", flush=True)
    last_err, fallback = None, None
    for attempt in range(12):
        seed = random.choice(SEEDS)
        try:
            raw = json.loads(call_gemini(key, series_prompt(past, seed, guidance, trends), 0.95))
            if isinstance(raw, list):
                raw = raw[0] if raw else {}
            parts = split_series(raw if isinstance(raw, dict) else {})
        except Exception as e:
            last_err = e
            print("series attempt failed:", e, flush=True)
            continue
        rule = parts[0]["rule"]
        dup = too_similar(rule, past)
        if dup:
            print(f"too close to an old story ({dup}); trying again", flush=True)
            past.append(rule)
            continue
        if not all(valid(p) for p in parts):
            print("a part didn't fit the format; trying again", flush=True)
            continue
        fallback = fallback or parts
        copy = too_similar(rule, [re.sub(r"\(\d[\d,]* views\)$", "", t) for t in trends])
        if copy:
            print(f"too close to a trending video ({copy}); trying again", flush=True)
            past.append(rule)
            continue
        good, why = series_ok(key, parts)
        if not good and attempt < 11:
            print("series rejected by editor (" + why + "); trying again", flush=True)
            continue
        meta_seo = seo(key, parts[0], trends, "short")
        for p in parts:
            apply_seo(p, meta_seo, p["part"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(parts[0], indent=2, ensure_ascii=False))
        # the later parts wait here; post.py queues them only after part 1 is really on YouTube
        (out.parent / "series_rest.json").write_text(json.dumps(parts[1:], indent=2, ensure_ascii=False))
        print("rule:", rule, "| series:", parts[0]["series_name"], "|",
              [len(p["scenes"]) for p in parts], "scenes per part | editor:", why, flush=True)
        return
    if fallback:  # never miss a day: use the first complete story we got
        print("no perfect story after 12 tries; using the first complete one", flush=True)
        parts = fallback
        meta_seo = seo(key, parts[0], trends, "short")
        for p in parts:
            apply_seo(p, meta_seo, p["part"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(parts[0], indent=2, ensure_ascii=False))
        (out.parent / "series_rest.json").write_text(json.dumps(parts[1:], indent=2, ensure_ascii=False))
        return
    raise SystemExit(f"could not write a usable series: {last_err}")


def main_single(out, key, state):
    past = [s.get("rule", "") for s in state.get("stories", [])]
    guidance = state.get("guidance", "")
    trends = trending()
    print(f"{len(trends)} trending stories for inspiration", flush=True)
    last_err = None
    for attempt in range(8):
        seed = random.choice(SEEDS)
        try:
            raw = json.loads(call_gemini(key, prompt(past, seed, guidance, trends), 0.95))
            if isinstance(raw, list):
                raw = raw[0] if raw else {}
            story = clean(raw if isinstance(raw, dict) else {})
        except Exception as e:
            last_err = e
            print("story attempt failed:", e, flush=True)
            continue
        dup = too_similar(story["rule"], past)
        if dup:
            print(f"too close to an old story ({dup}); trying again", flush=True)
            past.append(story["rule"])
            continue
        copy = too_similar(story["rule"], [re.sub(r"\(\d[\d,]* views\)$", "", t) for t in trends])
        if copy:
            print(f"too close to a trending video ({copy}); trying again", flush=True)
            continue
        if not valid(story):
            print("story didn't fit the format; trying again", flush=True)
            continue
        good, why = ending_ok(key, story)
        if not good and attempt < 7:
            print("story rejected by editor (" + why + "); trying again", flush=True)
            continue
        if os.environ.get("STORY_STYLE") == "pictures":
            story = plan_shots(key, story)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(story, indent=2, ensure_ascii=False))
        print("rule:", story["rule"], "|", len(story["scenes"]), "scenes", flush=True)
        return
    raise SystemExit(f"could not write a usable story: {last_err}")


if __name__ == "__main__":
    main()
