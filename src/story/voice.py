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
            subprocess.run(["curl", "-sL", "-o", str(model) + ext, base + ext], check=True)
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


def main():
    story = json.loads(Path(sys.argv[1]).read_text())
    out = Path(sys.argv[2])
    voice = sys.argv[3] if len(sys.argv) > 3 else "en-US-AndrewNeural"
    out.mkdir(parents=True, exist_ok=True)
    scenes = []
    for i, s in enumerate(story["scenes"]):
        text = re.sub(r"\s+", " ", s["narration"]).strip()
        path = out / f"voice_{i:02d}.mp3"
        try:
            words = asyncio.run(edge(text, voice, path, "+6%"))
        except Exception as e:
            print(f"edge-tts failed on scene {i} ({e}); using Piper", flush=True)
            words = piper(text, path)
        d = duration(path)
        scenes.append({"duration": round(d + PAUSE, 3), "audio": path.name, "words": words})
        print(f"scene {i}: {d:.2f}s, {len(words)} words", flush=True)
    (out / "timings.json").write_text(json.dumps({"voice": voice, "scenes": scenes}, indent=1))
    print("total", round(sum(s["duration"] for s in scenes), 1), "seconds")


if __name__ == "__main__":
    main()
