"""Cut one campaign VOD into ready-to-post vertical Shorts (v2 format).

Usage: python src/prepare.py <source_name>
Output: out/<source>/<source>_NN.mp4 + out/<source>/queue.json

v2: short clips (15-35s) that start on the action, a hook written for each clip, the game zoomed to
fill most of the phone screen, and big captions. Only the audio of the full VOD section is downloaded
for analysis; the chosen moments are then downloaded in 1080p, which is faster and sharper.
"""
import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np

from gem import call_gemini

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
WORK = ROOT / "work"
OUT = ROOT / "out"
STRAT_PATH = ROOT / "strategy.json"
try:
    STRAT = json.loads(STRAT_PATH.read_text()) if STRAT_PATH.exists() else {}
except ValueError:
    STRAT = {}
CLIP_MIN = int(STRAT.get("clip_min_sec", CFG["clip_min_sec"]))
CLIP_MAX = min(int(STRAT.get("clip_max_sec", CFG["clip_max_sec"])), int(CFG["clip_max_sec"]))  # owner's cap
CLIP_MIN = min(CLIP_MIN, CLIP_MAX - 5)
EXACT = CFG.get("clip_exact_sec")  # owner wants every clip exactly this long
if EXACT:
    CLIP_MIN = CLIP_MAX = int(EXACT)


def exact_window(s, e):
    """Make a pick exactly EXACT seconds while keeping the payoff: pad mostly after (reaction) when short,
    trim the start when long."""
    if not EXACT:
        return s, min(max(e, s + CLIP_MIN), s + CLIP_MAX)
    length = e - s
    if length > EXACT:
        s = e - EXACT
    elif length < EXACT:
        extra = EXACT - length
        s = max(0.0, s - extra * 0.3)
    return s, s + EXACT
PAD_BEFORE, PAD_AFTER = 3, 2


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def hms(t):
    h, m, s = [int(x) for x in t.split(":")]
    return h * 3600 + m * 60 + s


def to_hms(sec):
    sec = max(0, sec)
    return f"{int(sec // 3600):02d}:{int(sec % 3600 // 60):02d}:{sec % 60:06.3f}"


def duration_of(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return None


# ---------------------------------------------------------------- download
def download_audio(src):
    """Audio of the eligible VOD section only (small and fast); used to find the moments."""
    WORK.mkdir(exist_ok=True)
    audio = WORK / f"{src['name']}.wav"
    if audio.exists():
        return audio
    raw = WORK / f"{src['name']}_audio.m4a"
    if not raw.exists():
        try:
            run(["yt-dlp", "-f", "Audio_Only/ba/worst", "--download-sections", f"*{src['start']}-{src['end']}",
                 "-o", str(raw), src["url"]])
        except subprocess.CalledProcessError:  # no audio-only stream: take the smallest video
            run(["yt-dlp", "-f", "worst", "--download-sections", f"*{src['start']}-{src['end']}",
                 "-o", str(raw), src["url"]])
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-ac", "1", "-ar", "16000", str(audio)])
    return audio


def download_moment(src, abs_start, abs_end, path):
    """One moment in up to 1080p, with a little padding; returns how many seconds to skip at the start."""
    want_start = abs_start - PAD_BEFORE
    run(["yt-dlp", "-f", "b[height<=1080]/bv*[height<=1080]+ba/b", "--download-sections",
         f"*{to_hms(want_start)}-{to_hms(abs_end + PAD_AFTER)}", "--merge-output-format", "mp4",
         "-o", str(path), src["url"]])
    got = duration_of(path)
    wanted = (abs_end + PAD_AFTER) - want_start
    lead = max(0.0, (got or wanted) - wanted)  # the cut snaps to an earlier keyframe
    return PAD_BEFORE + lead


# ---------------------------------------------------------------- analysis
def loudness_per_second(audio):
    with wave.open(str(audio)) as w:
        sr = w.getframerate()
        data = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32)
    n = len(data) // sr
    rms = np.sqrt((data[: n * sr].reshape(n, sr) ** 2).mean(axis=1) + 1e-9)
    db = 20 * np.log10(rms + 1e-9)
    return (db - db.mean()) / (db.std() + 1e-9)  # z-score per second


def transcribe(audio, word_timestamps=False):
    from faster_whisper import WhisperModel
    model = WhisperModel(CFG["whisper_model"], device="cpu", compute_type="int8")
    segs, _ = model.transcribe(str(audio), vad_filter=True, word_timestamps=word_timestamps, language="en")
    return list(segs)


def candidate_windows(z, segments, used=(), win=40, count=36):
    speech = np.zeros(len(z))
    for s in segments:
        speech[int(s.start): int(s.end) + 1] += 1
    scores = []
    for start in range(0, max(1, len(z) - win), 4):
        w = z[start: start + win]
        top = np.sort(w)[-6:].mean()  # hype peaks
        talk = min(speech[start: start + win].mean(), 1.0)
        scores.append((top + 0.5 * talk, start))
    scores.sort(reverse=True)
    chosen = []
    for score, start in scores:
        if any(start < u_end and start + win > u_start for u_start, u_end in used):
            continue  # this moment was already posted
        if all(abs(start - c[1]) >= win for c in chosen):
            chosen.append((score, start))
        if len(chosen) >= count:
            break
    out = []
    for i, (score, start) in enumerate(chosen):
        end = start + win
        peak = start + int(np.argmax(z[start:end]))
        lines = [f"[{int(s.start)}] {s.text.strip()}" for s in segments if s.end > start - 8 and s.start < end + 8]
        out.append({"id": i, "start": max(0, start - 8), "end": end + 8, "loudest_second": peak,
                    "score": round(float(score), 2), "transcript": " ".join(lines)[:1400]})
    return out


def fallback_hook(text):
    """A hook taken from what they actually say, never a generic phrase."""
    for part in re.split(r"(?<=[!?.])\s+", re.sub(r"\[\d+\]\s*", "", text or "")):
        words = part.strip().split()
        if 2 <= len(words) <= 7 and part.strip().endswith(("!", "?")):
            return " ".join(words).upper()[:40]
    return "SYPHER, REPLAYS & MADDY GO CRAZY"


def gemini_pick(cands, n):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    prompt = f"""You are an expert YouTube Shorts editor. The footage is a Fortnite stream where SypherPK, Replays and
Maddynf play together. Below are {len(cands)} candidate windows (seconds from the start) with a hype score,
the loudest second, and a timestamped transcript ([seconds] text).

Pick the {n} moments with the best chance of going viral as Shorts. The winning formula on THIS channel is ONE
absurd or surprising event that a stranger understands in one second (someone rolls off the map for a full minute,
a genuine shocked reaction, a ridiculous fail, chaos between the three). Avoid routine achievements (an ordinary
hole in one, a normal win, a regular steal): many clippers post those and they got 0 views here.
Our results so far:
{json.dumps({"hits": CFG.get("proven_hits", []), "flops": CFG.get("flops", [])}, ensure_ascii=False)}
For each pick:
- "start": begin 1-2 seconds BEFORE the action starts. No warm-up talk; the first second must already be interesting.
- "end": right after the payoff/reaction lands. {("Every clip must be EXACTLY " + str(EXACT) + " seconds (end = start + " + str(EXACT) + "), so choose a start that puts the payoff near the end.") if EXACT else ("Total length " + str(CLIP_MIN) + "-" + str(CLIP_MAX) + " seconds; shorter is better.")}
- "hook": 3-7 word on-screen text in CAPS that makes people stay to see the payoff, specific to THIS clip
  (e.g. "HE'S BEEN ROLLING FOR 60 SECONDS", "SYPHER DID NOT SEE THIS COMING"). Never generic like "WAIT FOR IT".
{("Clips are exactly " + str(EXACT) + " seconds long.") if EXACT else ("Clips must be at most " + str(CLIP_MAX) + " seconds.")}
- "title": like the hits: say plainly WHAT happens, with one specific detail in CAPS and one fitting emoji at the end
  (e.g. "Sypher Rolled Off the Map for a FULL MINUTE 😂"). Max 60 chars, names Sypher, Replays or Maddynf, no hashtags,
  positive tone, no vague hype words (insane, clutch, nails, legendary), must match what actually happens.
- "why": one short phrase on why this will hold viewers.
Skip moments that only make sense with earlier context. Never mock or hate on the streamers.
{("What has worked on this channel: " + STRAT["moment_guidance"]) if STRAT.get("moment_guidance") else ""}
{("Title style that works: " + STRAT["title_guidance"]) if STRAT.get("title_guidance") else ""}
{("Hook style that works: " + STRAT["hook_guidance"]) if STRAT.get("hook_guidance") else ""}
Return ONLY a JSON array: [{{"id":0,"start":123,"end":148,"hook":"...","title":"...","why":"..."}}]

Candidates:
{json.dumps(cands)}"""
    try:
        text = call_gemini(key, prompt, 0.6)
        picks = json.loads(text)
        if isinstance(picks, dict):  # sometimes wrapped like {"clips": [...]}
            picks = next((v for v in picks.values() if isinstance(v, list)), [])
        good = []
        for p in picks if isinstance(picks, list) else []:
            if not isinstance(p, dict) or not isinstance(p.get("title"), str) or not p["title"].strip():
                continue
            try:
                s, e = float(p["start"]), float(p["end"])
            except (KeyError, TypeError, ValueError):
                continue
            hook = p.get("hook") if isinstance(p.get("hook"), str) else ""
            if not hook.strip() or "WAIT FOR IT" in hook.upper():
                src = next((c for c in cands if c["id"] == p.get("id")), {})
                p["hook"] = fallback_hook(src.get("transcript"))
            s, e = exact_window(max(0.0, s), e)
            good.append({**p, "start": s, "end": e})
        print(f"Gemini picked {len(good)} clips", flush=True)
        if not good:
            print(f"Gemini returned nothing usable: {text[:300]}", flush=True)
        return good[:n] or None
    except Exception as e:  # fall back to loudness picks
        print("Gemini failed, using loudness picks:", e, flush=True)
        return None


# ---------------------------------------------------------------- render
def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words, hook, duration, path, hook_y=250, cap_y=330, tag_y=120, tag_bottom=False):
    tag_align = 2 if tag_bottom else 8
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,92,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,8,3,2,50,50,{cap_y},1
Style: Hot,DejaVu Sans,92,&H0000E5FF,&H0000E5FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,8,3,2,50,50,{cap_y},1
Style: Hook,DejaVu Sans,84,&H0000E5FF,&H0000E5FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,8,3,8,50,50,{hook_y},1
Style: Tag,DejaVu Sans,40,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,4,1,{tag_align},50,50,{tag_y},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Tag,,0,0,0,,{ass_escape(CFG['overlay_tag'])}",
        f"Dialogue: 0,{ass_time(0)},{ass_time(min(duration, 3.5))},Hook,,0,0,0,,{{\\fad(0,250)}}{ass_escape(hook.upper())}",
    ]
    chunk = []

    def flush(ch):
        text = " ".join(x.word.strip() for x in ch).upper()
        style = "Hot" if text.endswith(("!", "?")) else "Cap"
        lines.append(f"Dialogue: 1,{ass_time(ch[0].start)},{ass_time(ch[-1].end + 0.05)},{style},,0,0,0,,"
                     f"{{\\fscx115\\fscy115\\t(0,80,\\fscx100\\fscy100)}}{ass_escape(text)}")
    for w in words:
        if w.start < 0 or w.end > duration + 0.5:
            continue
        chunk.append(w)
        if len(chunk) == 3 or w.word.strip().endswith((".", "!", "?", ",")):
            flush(chunk)
            chunk = []
    if chunk:
        flush(chunk)
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def video_size(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                        "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        w, h = r.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except ValueError:
        return 1920, 1080


def stacked_filter(cam, iw, ih, ass):
    """Streamer's face cam full-width on top, gameplay filling the rest of the screen below."""
    cx, cy, cw, ch = (int(round(v)) for v in (cam["x"] * iw, cam["y"] * ih, cam["w"] * iw, cam["h"] * ih))
    cw, ch = cw // 2 * 2, ch // 2 * 2
    cam_h = min(760, max(480, int(1080 * ch / cw) // 2 * 2))
    game_h = 1920 - cam_h
    gw = min(iw, int(ih * 1080 / game_h) // 2 * 2)          # same shape as the space it fills
    gx = max(cx + cw + 4, (iw - gw) // 2)                    # keep the face cam out of the game view
    gx = min(gx, iw - gw)
    vf = (f"[0:v]crop={cw}:{ch}:{cx}:{cy},scale=1080:{cam_h}:flags=lanczos,setsar=1[cam];"
          f"[0:v]crop={gw}:{ih}:{gx}:0,scale=1080:{game_h}:flags=lanczos,setsar=1[game];"
          f"[cam][game]vstack=inputs=2,drawbox=x=0:y={cam_h - 3}:w=1080:h=6:color=black@0.9:t=fill,"
          f"ass={ass}[v]")
    return vf, cam_h


def render(raw, skip, length, hook, out_path, cam=None):
    tmp = WORK / "cut.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{skip:.3f}", "-i", str(raw), "-t", f"{length:.3f}",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-c:a", "aac", "-b:a", "192k", str(tmp)])
    wav = WORK / "cut.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-ac", "1", "-ar", "16000", str(wav)])
    words = [w for s in transcribe(wav, word_timestamps=True) for w in (s.words or [])]
    ass = WORK / "cut.ass"
    if cam:
        iw, ih = video_size(tmp)
        vf, cam_h = stacked_filter(cam, iw, ih, ass)
        build_ass(words, hook, length, ass, hook_y=cam_h + 40, cap_y=300, tag_y=70, tag_bottom=True)
    else:
        build_ass(words, hook, length, ass)
        vf = None
    # No face cam known: game zoomed into a big centre square with a blurred copy behind.
    vf = vf or ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=25:3,eq=brightness=-0.08[bg];"
          "[0:v]crop='min(iw,ih)':ih,scale=1080:-2:flags=lanczos[fg];"
          "[bg][fg]overlay=(W-w)/2:(H-h)/2-60,"
          f"ass={ass}[v]")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-filter_complex", vf,
         "-map", "[v]", "-map", "0:a", "-r", "30", "-c:v", "libx264", "-preset", "medium",
         "-crf", "19", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out_path)])


# ---------------------------------------------------------------- main
def posted_windows(name, offset):
    """Moments already posted from this POV (never clip those again)."""
    try:
        queue = json.loads((ROOT / "queue.json").read_text())
        posted = {p["file"] for p in json.loads((ROOT / "state.json").read_text()).get("posted", [])}
    except (OSError, ValueError):
        return []
    return [(c["vod_start"] - offset, c["vod_end"] - offset) for c in queue
            if c.get("source") == name and c["file"] in posted and "vod_start" in c]


def next_number(name):
    try:
        queue = json.loads((ROOT / "queue.json").read_text())
    except (OSError, ValueError):
        queue = []
    nums = [int(m.group(1)) for c in queue for m in [re.search(rf"{name}_(\d+)", c.get("file", ""))] if m]
    return max(nums or [0]) + 1


def main(name):
    src = next(s for s in CFG["sources"] if s["name"] == name)
    out_dir = OUT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    audio = download_audio(src)
    offset = hms(src["start"])
    z = loudness_per_second(audio)
    segments = transcribe(audio)
    cands = candidate_windows(z, segments, posted_windows(name, offset))
    n = CFG["clips_per_source"]
    picks = gemini_pick(cands, n)
    if not picks:
        length = (CLIP_MIN + CLIP_MAX) // 2
        picks = [{"id": c["id"], "start": max(0, c["loudest_second"] - length * 0.45),
                  "end": max(0, c["loudest_second"] - length * 0.45) + length,
                  "title": "Sypher, Replays & Maddynf went CRAZY here", "hook": fallback_hook(c["transcript"])}
                 for c in cands[:n]]
    queue = []
    for i, p in enumerate(picks, next_number(name)):
        fname = f"{name}_{i:02d}.mp4"
        start, end = float(p["start"]), float(p["end"])
        raw = WORK / f"raw_{i}.mp4"
        try:
            skip = download_moment(src, offset + start, offset + end, raw)
            render(raw, skip, end - start, p.get("hook") or "SYPHER, REPLAYS & MADDY", out_dir / fname,
                   cam=src.get("facecam"))
        except subprocess.CalledProcessError as e:
            print("clip failed, skipping:", e)
            continue
        finally:
            raw.unlink(missing_ok=True)
        said = re.sub(r"\[\d+\]\s*", "", next((c["transcript"] for c in cands if c["id"] == p.get("id")), ""))[:300]
        queue.append({"file": fname, "source": name, "title": p["title"].strip()[:90], "said": said,
                      "hook": p.get("hook"), "duration": round(end - start),
                      "format": "v3" if src.get("facecam") else "v2",
                      "vod_start": offset + start, "vod_end": offset + end})
    (out_dir / "queue.json").write_text(json.dumps(queue, indent=2))
    print(f"made {len(queue)} clips for {name}")


if __name__ == "__main__":
    main(sys.argv[1])
