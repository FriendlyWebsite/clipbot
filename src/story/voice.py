"""Narrate each scene with a free voice and record when every word is spoken.

Usage: python src/story/voice.py story.json out_dir [voice]
Writes out_dir/voice_XX.mp3 and out_dir/timings.json:
  {"scenes": [{"duration": s, "audio": "voice_00.mp3", "words": [{"w": "In", "start": 0.05, "end": 0.2}, ...]}]}
Uses Microsoft Edge's free online voices (edge-tts); falls back to Piper (offline) if that fails.
"""
import asyncio
import json
import re
import subprocess
import sys
from pathlib import Path

PAUSE = 0.35  # silence after each scene's line


def duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


async def edge(text, voice, path, rate):
    import edge_tts
    words, audio = [], bytearray()
    com = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
    async for chunk in com.stream():
        if chunk["type"] == "audio":
            audio.extend(chunk["data"])
        elif chunk["type"] == "WordBoundary":
            s = chunk["offset"] / 1e7
            words.append({"w": chunk["text"], "start": round(s, 3), "end": round(s + chunk["duration"] / 1e7, 3)})
    if not audio:
        raise RuntimeError("no audio from edge-tts")
    Path(path).write_bytes(bytes(audio))
    return words


def piper(text, path):
    """Offline fallback: Piper TTS. Word times are estimated from letter counts."""
    model = Path("/tmp/piper/en_US-ryan-high.onnx")
    if not model.exists():
        model.parent.mkdir(parents=True, exist_ok=True)
        base = "https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/ryan/high/en_US-ryan-high.onnx"
        for ext in ("", ".json"):
            subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(model) + ext, base + ext], check=True)
    wav = str(path) + ".wav"
    subprocess.run(["piper", "--model", str(model), "--output_file", wav], input=text, text=True, check=True)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-b:a", "160k", str(path)], check=True)
    total = duration(path)
    toks = text.split()
    weights = [len(t) + 2 for t in toks]
    t, words = 0.08, []
    for tok, wgt in zip(toks, weights):
        d = (total - 0.16) * wgt / sum(weights)
        words.append({"w": tok, "start": round(t, 3), "end": round(t + d, 3)})
        t += d
    return words


def edge_retry(text, voice, path, tries=6):
    """The free voice sometimes drops the connection for a moment: wait and try again."""
    import time
    last = None
    for k in range(tries):
        try:
            return asyncio.run(edge(text, voice, path, "+6%"))
        except Exception as e:
            last = e
            wait = [2, 5, 10, 20, 30, 45][k]
            print(f"  voice hiccup ({str(e)[:80]}); retrying in {wait}s", flush=True)
            time.sleep(wait)
    raise RuntimeError(last)


def main():
    import time
    story = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    voice = sys.argv[3] if len(sys.argv) > 3 else "en-US-AndrewNeural"
    out.mkdir(parents=True, exist_ok=True)
    texts = [re.sub(r"\s+", " ", s["narration"]).strip() for s in story["scenes"]]
    words_all, engine = [], "edge"
    try:
        for i, text in enumerate(texts):
            words_all.append(edge_retry(text, voice, out / f"voice_{i:02d}.mp3"))
            time.sleep(0.8)  # be gentle with the free service
    except Exception as e:
        # never mix two voices in one video: redo every line with the offline voice
        print(f"online voice unavailable ({e}); narrating the whole story with Piper", flush=True)
        engine, words_all = "piper", [piper(t, out / f"voice_{i:02d}.mp3") for i, t in enumerate(texts)]
    scenes = []
    for i, words in enumerate(words_all):
        path = out / f"voice_{i:02d}.mp3"
        d = duration(path)
        scenes.append({"duration": round(d + PAUSE, 3), "audio": path.name, "words": words})
        print(f"scene {i}: {d:.2f}s, {len(words)} words", flush=True)
    (out / "timings.json").write_text(json.dumps({"voice": voice if engine == "edge" else "piper-ryan",
                                                  "scenes": scenes}, indent=1))
    print("total", round(sum(s["duration"] for s in scenes), 1), "seconds")


if __name__ == "__main__":
    main()
