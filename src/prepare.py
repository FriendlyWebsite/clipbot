"""Cut one campaign VOD into ready-to-post vertical Shorts.

Usage: python src/prepare.py <source_name>
Output: out/<source>/<source>_NN.mp4 + out/<source>/queue.json
"""
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
WORK = ROOT / "work"
OUT = ROOT / "out"


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def hms(t):
    h, m, s = [int(x) for x in t.split(":")]
    return h * 3600 + m * 60 + s


# ---------------------------------------------------------------- download
def download(src):
    WORK.mkdir(exist_ok=True)
    video = WORK / f"{src['name']}.mp4"
    if not video.exists():
        run([
            "yt-dlp", "-f", "b[height<=720]/b",
            "--download-sections", f"*{src['start']}-{src['end']}",
            "-o", str(video), src["url"],
        ])
    audio = WORK / f"{src['name']}.wav"
    if not audio.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
             "-ac", "1", "-ar", "16000", str(audio)])
    return video, audio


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
    segs, _ = model.transcribe(str(audio), vad_filter=True, word_timestamps=word_timestamps)
    return list(segs)


def candidate_windows(z, segments, win=45, count=30):
    speech = np.zeros(len(z))
    for s in segments:
        speech[int(s.start): int(s.end) + 1] += 1
    scores = []
    for start in range(0, max(1, len(z) - win), 5):
        w = z[start: start + win]
        top = np.sort(w)[-8:].mean()  # hype peaks
        talk = min(speech[start: start + win].mean(), 1.0)
        scores.append((top + 0.5 * talk, start))
    scores.sort(reverse=True)
    chosen = []
    for score, start in scores:
        if all(abs(start - c[1]) >= win for c in chosen):
            chosen.append((score, start))
        if len(chosen) >= count:
            break
    out = []
    for i, (score, start) in enumerate(chosen):
        end = start + win
        text = " ".join(s.text.strip() for s in segments if s.end > start - 10 and s.start < end + 10)
        out.append({"id": i, "start": max(0, start - 10), "end": end + 10,
                    "score": round(float(score), 2), "text": text[:1200]})
    return out


def gemini_pick(cands, n):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    prompt = f"""You pick the best moments from a Fortnite stream where SypherPK, Replays and Maddynf play together.
Below are {len(cands)} candidate windows (seconds from start), with a loudness/hype score and what was said.
Pick the {n} most entertaining, self-contained moments for YouTube Shorts (funny, clutch, hype, chaotic reactions).
For each, choose a tight start/end inside its window, {CFG['clip_min_sec']}-{CFG['clip_max_sec']} seconds long, starting right before the action.
Write:
- "title": catchy English YouTube Shorts title, max 60 chars, must name Sypher, Replays or Maddynf, no hashtags, positive tone (never mock or hate on them).
- "hook": 2-6 word English on-screen hook in caps.
Return ONLY a JSON array: [{{"id":0,"start":123,"end":160,"title":"...","hook":"..."}}]

Candidates:
{json.dumps(cands)}"""
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{CFG['gemini_model']}:generateContent?key={key}")
    try:
        r = requests.post(url, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
        }, timeout=120)
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        picks = json.loads(text)
        good = []
        for p in picks:
            dur = float(p["end"]) - float(p["start"])
            if CFG["clip_min_sec"] <= dur <= CFG["clip_max_sec"] + 2 and p.get("title"):
                good.append(p)
        return good[:n] or None
    except Exception as e:  # fall back to loudness picks
        print("Gemini failed, using loudness picks:", e)
        return None


# ---------------------------------------------------------------- render
def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words, hook, duration, path):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,2,60,60,520,1
Style: Hook,DejaVu Sans,70,&H0000E5FF,&H0000E5FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,8,60,60,260,1
Style: Tag,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,4,1,8,60,60,180,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Tag,,0,0,0,,{ass_escape(CFG['overlay_tag'])}",
        f"Dialogue: 0,{ass_time(0)},{ass_time(min(duration, 4))},Hook,,0,0,0,,{ass_escape(hook.upper())}",
    ]
    chunk = []
    for w in words:
        chunk.append(w)
        if len(chunk) == 3 or w.word.strip().endswith((".", "!", "?", ",")):
            text = " ".join(x.word.strip() for x in chunk).upper()
            lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
            chunk = []
    if chunk:
        text = " ".join(x.word.strip() for x in chunk).upper()
        lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def render(video, start, end, hook, out_path):
    tmp = WORK / "cut.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-to", str(end), "-i", str(video),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", str(tmp)])
    wav = WORK / "cut.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-ac", "1", "-ar", "16000", str(wav)])
    words = [w for s in transcribe(wav, word_timestamps=True) for w in (s.words or [])]
    ass = WORK / "cut.ass"
    build_ass(words, hook, end - start, ass)
    vf = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
          "[0:v]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,"
          f"ass={ass}[v]")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-filter_complex", vf,
         "-map", "[v]", "-map", "0:a", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out_path)])


# ---------------------------------------------------------------- main
def main(name):
    src = next(s for s in CFG["sources"] if s["name"] == name)
    out_dir = OUT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    video, audio = download(src)
    z = loudness_per_second(audio)
    segments = transcribe(audio)
    cands = candidate_windows(z, segments)
    n = CFG["clips_per_source"]
    picks = gemini_pick(cands, n)
    if not picks:
        picks = [{"id": c["id"], "start": c["start"] + 5, "end": c["start"] + 50,
                  "title": "Sypher, Replays & Maddynf went CRAZY here", "hook": "WAIT FOR IT"}
                 for c in cands[:n]]
    queue = []
    for i, p in enumerate(picks, 1):
        fname = f"{name}_{i:02d}.mp4"
        start, end = float(p["start"]), float(p["end"])
        try:
            render(video, start, end, p.get("hook", "WAIT FOR IT"), out_dir / fname)
        except subprocess.CalledProcessError as e:
            print("render failed, skipping:", e)
            continue
        offset = hms(src["start"])
        queue.append({"file": fname, "source": name, "title": p["title"].strip(),
                      "vod_start": offset + start, "vod_end": offset + end})
    (out_dir / "queue.json").write_text(json.dumps(queue, indent=2))
    print(f"made {len(queue)} clips for {name}")


if __name__ == "__main__":
    main(sys.argv[1])
"""Cut one campaign VOD into ready-to-post vertical Shorts.

Usage: python src/prepare.py <source_name>
Output: out/<source>/<source>_NN.mp4 + out/<source>/queue.json
"""
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
WORK = ROOT / "work"
OUT = ROOT / "out"


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def hms(t):
    h, m, s = [int(x) for x in t.split(":")]
    return h * 3600 + m * 60 + s


# ---------------------------------------------------------------- download
def download(src):
    WORK.mkdir(exist_ok=True)
    video = WORK / f"{src['name']}.mp4"
    if not video.exists():
        run([
            "yt-dlp", "-f", "b[height<=720]/b",
            "--download-sections", f"*{src['start']}-{src['end']}",
            "-o", str(video), src["url"],
        ])
    audio = WORK / f"{src['name']}.wav"
    if not audio.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
             "-ac", "1", "-ar", "16000", str(audio)])
    return video, audio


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
    segs, _ = model.transcribe(str(audio), vad_filter=True, word_timestamps=word_timestamps)
    return list(segs)


def candidate_windows(z, segments, win=45, count=30):
    speech = np.zeros(len(z))
    for s in segments:
        speech[int(s.start): int(s.end) + 1] += 1
    scores = []
    for start in range(0, max(1, len(z) - win), 5):
        w = z[start: start + win]
        top = np.sort(w)[-8:].mean()  # hype peaks
        talk = min(speech[start: start + win].mean(), 1.0)
        scores.append((top + 0.5 * talk, start))
    scores.sort(reverse=True)
    chosen = []
    for score, start in scores:
        if all(abs(start - c[1]) >= win for c in chosen):
            chosen.append((score, start))
        if len(chosen) >= count:
            break
    out = []
    for i, (score, start) in enumerate(chosen):
        end = start + win
        text = " ".join(s.text.strip() for s in segments if s.end > start - 10 and s.start < end + 10)
        out.append({"id": i, "start": max(0, start - 10), "end": end + 10,
                    "score": round(float(score), 2), "text": text[:1200]})
    return out


def gemini_pick(cands, n):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    prompt = f"""You pick the best moments from a Fortnite stream where SypherPK, Replays and Maddynf play together.
Below are {len(cands)} candidate windows (seconds from start), with a loudness/hype score and what was said.
Pick the {n} most entertaining, self-contained moments for YouTube Shorts (funny, clutch, hype, chaotic reactions).
For each, choose a tight start/end inside its window, {CFG['clip_min_sec']}-{CFG['clip_max_sec']} seconds long, starting right before the action.
Write:
- "title": catchy English YouTube Shorts title, max 60 chars, must name Sypher, Replays or Maddynf, no hashtags, positive tone (never mock or hate on them).
- "hook": 2-6 word English on-screen hook in caps.
Return ONLY a JSON array: [{{"id":0,"start":123,"end":160,"title":"...","hook":"..."}}]

Candidates:
{json.dumps(cands)}"""
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{CFG['gemini_model']}:generateContent?key={key}")
    try:
        r = requests.post(url, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
        }, timeout=120)
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        picks = json.loads(text)
        good = []
        for p in picks:
            dur = float(p["end"]) - float(p["start"])
            if CFG["clip_min_sec"] <= dur <= CFG["clip_max_sec"] + 2 and p.get("title"):
                good.append(p)
        return good[:n] or None
    except Exception as e:  # fall back to loudness picks
        print("Gemini failed, using loudness picks:", e)
        return None


# ---------------------------------------------------------------- render
def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words, hook, duration, path):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,2,60,60,520,1
Style: Hook,DejaVu Sans,70,&H0000E5FF,&H0000E5FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,8,60,60,260,1
Style: Tag,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,4,1,8,60,60,180,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Tag,,0,0,0,,{ass_escape(CFG['overlay_tag'])}",
        f"Dialogue: 0,{ass_time(0)},{ass_time(min(duration, 4))},Hook,,0,0,0,,{ass_escape(hook.upper())}",
    ]
    chunk = []
    for w in words:
        chunk.append(w)
        if len(chunk) == 3 or w.word.strip().endswith((".", "!", "?", ",")):
            text = " ".join(x.word.strip() for x in chunk).upper()
            lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
            chunk = []
    if chunk:
        text = " ".join(x.word.strip() for x in chunk).upper()
        lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def render(video, start, end, hook, out_path):
    tmp = WORK / "cut.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-to", str(end), "-i", str(video),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", str(tmp)])
    wav = WORK / "cut.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-ac", "1", "-ar", "16000", str(wav)])
    words = [w for s in transcribe(wav, word_timestamps=True) for w in (s.words or [])]
    ass = WORK / "cut.ass"
    build_ass(words, hook, end - start, ass)
    vf = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
          "[0:v]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,"
          f"ass={ass}[v]")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-filter_complex", vf,
         "-map", "[v]", "-map", "0:a", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out_path)])


# ---------------------------------------------------------------- main
def main(name):
    src = next(s for s in CFG["sources"] if s["name"] == name)
    out_dir = OUT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    video, audio = download(src)
    z = loudness_per_second(audio)
    segments = transcribe(audio)
    cands = candidate_windows(z, segments)
    n = CFG["clips_per_source"]
    picks = gemini_pick(cands, n)
    if not picks:
        picks = [{"id": c["id"], "start": c["start"] + 5, "end": c["start"] + 50,
                  "title": "Sypher, Replays & Maddynf went CRAZY here", "hook": "WAIT FOR IT"}
                 for c in cands[:n]]
    queue = []
    for i, p in enumerate(picks, 1):
        fname = f"{name}_{i:02d}.mp4"
        start, end = float(p["start"]), float(p["end"])
        try:
            render(video, start, end, p.get("hook", "WAIT FOR IT"), out_dir / fname)
        except subprocess.CalledProcessError as e:
            print("render failed, skipping:", e)
            continue
        offset = hms(src["start"])
        queue.append({"file": fname, "source": name, "title": p["title"].strip(),
                      "vod_start": offset + start, "vod_end": offset + end})
    (out_dir / "queue.json").write_text(json.dumps(queue, indent=2))
    print(f"made {len(queue)} clips for {name}")


if __name__ == "__main__":
    main(sys.argv[1])
"""Cut one campaign VOD into ready-to-post vertical Shorts.

Usage: python src/prepare.py <source_name>
Output: out/<source>/<source>_NN.mp4 + out/<source>/queue.json
"""
import json
import os
import subprocess
import sys
import wave
from pathlib import Path

import numpy as np
import requests

ROOT = Path(__file__).resolve().parent.parent
CFG = json.loads((ROOT / "config.json").read_text())
WORK = ROOT / "work"
OUT = ROOT / "out"


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def hms(t):
    h, m, s = [int(x) for x in t.split(":")]
    return h * 3600 + m * 60 + s


# ---------------------------------------------------------------- download
def download(src):
    WORK.mkdir(exist_ok=True)
    video = WORK / f"{src['name']}.mp4"
    if not video.exists():
        run([
            "yt-dlp", "-f", "b[height<=720]/b",
            "--download-sections", f"*{src['start']}-{src['end']}",
            "--force-keyframes-at-cuts",
            "-o", str(video), src["url"],
        ])
    audio = WORK / f"{src['name']}.wav"
    if not audio.exists():
        run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(video),
             "-ac", "1", "-ar", "16000", str(audio)])
    return video, audio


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
    segs, _ = model.transcribe(str(audio), vad_filter=True, word_timestamps=word_timestamps)
    return list(segs)


def candidate_windows(z, segments, win=45, count=30):
    speech = np.zeros(len(z))
    for s in segments:
        speech[int(s.start): int(s.end) + 1] += 1
    scores = []
    for start in range(0, max(1, len(z) - win), 5):
        w = z[start: start + win]
        top = np.sort(w)[-8:].mean()  # hype peaks
        talk = min(speech[start: start + win].mean(), 1.0)
        scores.append((top + 0.5 * talk, start))
    scores.sort(reverse=True)
    chosen = []
    for score, start in scores:
        if all(abs(start - c[1]) >= win for c in chosen):
            chosen.append((score, start))
        if len(chosen) >= count:
            break
    out = []
    for i, (score, start) in enumerate(chosen):
        end = start + win
        text = " ".join(s.text.strip() for s in segments if s.end > start - 10 and s.start < end + 10)
        out.append({"id": i, "start": max(0, start - 10), "end": end + 10,
                    "score": round(float(score), 2), "text": text[:1200]})
    return out


def gemini_pick(cands, n):
    key = os.environ.get("GEMINI_API_KEY")
    if not key:
        return None
    prompt = f"""You pick the best moments from a Fortnite stream where SypherPK, Replays and Maddynf play together.
Below are {len(cands)} candidate windows (seconds from start), with a loudness/hype score and what was said.
Pick the {n} most entertaining, self-contained moments for YouTube Shorts (funny, clutch, hype, chaotic reactions).
For each, choose a tight start/end inside its window, {CFG['clip_min_sec']}-{CFG['clip_max_sec']} seconds long, starting right before the action.
Write:
- "title": catchy English YouTube Shorts title, max 60 chars, must name Sypher, Replays or Maddynf, no hashtags, positive tone (never mock or hate on them).
- "hook": 2-6 word English on-screen hook in caps.
Return ONLY a JSON array: [{{"id":0,"start":123,"end":160,"title":"...","hook":"..."}}]

Candidates:
{json.dumps(cands)}"""
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{CFG['gemini_model']}:generateContent?key={key}")
    try:
        r = requests.post(url, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.7},
        }, timeout=120)
        r.raise_for_status()
        text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
        picks = json.loads(text)
        good = []
        for p in picks:
            dur = float(p["end"]) - float(p["start"])
            if CFG["clip_min_sec"] <= dur <= CFG["clip_max_sec"] + 2 and p.get("title"):
                good.append(p)
        return good[:n] or None
    except Exception as e:  # fall back to loudness picks
        print("Gemini failed, using loudness picks:", e)
        return None


# ---------------------------------------------------------------- render
def ass_time(t):
    h, rem = divmod(max(t, 0), 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def ass_escape(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(words, hook, duration, path):
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,78,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,2,60,60,520,1
Style: Hook,DejaVu Sans,70,&H0000E5FF,&H0000E5FF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,8,60,60,260,1
Style: Tag,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,4,1,8,60,60,180,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [
        f"Dialogue: 0,{ass_time(0)},{ass_time(duration)},Tag,,0,0,0,,{ass_escape(CFG['overlay_tag'])}",
        f"Dialogue: 0,{ass_time(0)},{ass_time(min(duration, 4))},Hook,,0,0,0,,{ass_escape(hook.upper())}",
    ]
    chunk = []
    for w in words:
        chunk.append(w)
        if len(chunk) == 3 or w.word.strip().endswith((".", "!", "?", ",")):
            text = " ".join(x.word.strip() for x in chunk).upper()
            lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
            chunk = []
    if chunk:
        text = " ".join(x.word.strip() for x in chunk).upper()
        lines.append(f"Dialogue: 1,{ass_time(chunk[0].start)},{ass_time(chunk[-1].end)},Cap,,0,0,0,,{ass_escape(text)}")
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def render(video, start, end, hook, out_path):
    tmp = WORK / "cut.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-ss", str(start), "-to", str(end), "-i", str(video),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-c:a", "aac", str(tmp)])
    wav = WORK / "cut.wav"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-ac", "1", "-ar", "16000", str(wav)])
    words = [w for s in transcribe(wav, word_timestamps=True) for w in (s.words or [])]
    ass = WORK / "cut.ass"
    build_ass(words, hook, end - start, ass)
    vf = ("[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:2[bg];"
          "[0:v]scale=1080:-2[fg];[bg][fg]overlay=(W-w)/2:(H-h)/2,"
          f"ass={ass}[v]")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(tmp), "-filter_complex", vf,
         "-map", "[v]", "-map", "0:a", "-r", "30", "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "21", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
         "-movflags", "+faststart", str(out_path)])


# ---------------------------------------------------------------- main
def main(name):
    src = next(s for s in CFG["sources"] if s["name"] == name)
    out_dir = OUT / name
    out_dir.mkdir(parents=True, exist_ok=True)
    video, audio = download(src)
    z = loudness_per_second(audio)
    segments = transcribe(audio)
    cands = candidate_windows(z, segments)
    n = CFG["clips_per_source"]
    picks = gemini_pick(cands, n)
    if not picks:
        picks = [{"id": c["id"], "start": c["start"] + 5, "end": c["start"] + 50,
                  "title": "Sypher, Replays & Maddynf went CRAZY here", "hook": "WAIT FOR IT"}
                 for c in cands[:n]]
    queue = []
    for i, p in enumerate(picks, 1):
        fname = f"{name}_{i:02d}.mp4"
        start, end = float(p["start"]), float(p["end"])
        try:
            render(video, start, end, p.get("hook", "WAIT FOR IT"), out_dir / fname)
        except subprocess.CalledProcessError as e:
            print("render failed, skipping:", e)
            continue
        offset = hms(src["start"])
        queue.append({"file": fname, "source": name, "title": p["title"].strip(),
                      "vod_start": offset + start, "vod_end": offset + end})
    (out_dir / "queue.json").write_text(json.dumps(queue, indent=2))
    print(f"made {len(queue)} clips for {name}")


if __name__ == "__main__":
    main(sys.argv[1])
