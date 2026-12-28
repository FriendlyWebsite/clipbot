"""Make one finished story Short: write -> voice -> animate -> music -> captions -> final MP4.

Usage: python src/story/build.py out_dir [--fast] [--story existing_story.json]
Output: out_dir/final.mp4 and out_dir/meta.json (title, description, tags, rule)
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
FPS = 24
WIDE = os.environ.get("STORY_ASPECT") == "wide"  # 16:9 long videos
W, H = (1920, 1080) if WIDE else (1080, 1920)
FONT_NAME = "DejaVu Sans"


def run(cmd, **kw):
    print("+", " ".join(str(c) for c in cmd)[:300], flush=True)
    subprocess.run([str(c) for c in cmd], check=True, **kw)


def step(name, t0):
    print(f"== {name} done in {time.time() - t0:.0f}s", flush=True)
    return time.time()


def ass_time(t):
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def esc(s):
    return s.replace("{", "(").replace("}", ")").replace("\n", " ")


def wrap(text, width=22):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = (cur + " " + w).strip()
    if cur:
        lines.append(cur)
    return "\\N".join(lines)


STYLES_TALL = """Style: Cap,{F},96,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,9,3,2,90,150,640,1
Style: Hot,{F},96,&H0000E5FF,&H0000E5FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,9,3,2,90,150,640,1
Style: Rule,{F},70,&H00FFFFFF,&H00FFFFFF,&H00000000,&HB4000000,1,0,0,0,100,100,0,0,3,14,0,8,70,70,170,1
Style: Part,{F},58,&H00FFFFFF,&H00FFFFFF,&H000000E6,&H000000E6,1,0,0,0,100,100,0,0,3,16,0,8,70,70,120,1
Style: Next,{F},104,&H00FFFFFF,&H00FFFFFF,&H000000E6,&H000000E6,1,0,0,0,100,100,0,0,3,26,0,5,60,60,0,1
"""
STYLES_WIDE = """Style: Cap,{F},72,&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,7,3,2,160,160,70,1
Style: Hot,{F},72,&H0000E5FF,&H0000E5FF,&H00000000,&H96000000,1,0,0,0,100,100,0,0,1,7,3,2,160,160,70,1
Style: Rule,{F},58,&H00FFFFFF,&H00FFFFFF,&H00000000,&HB4000000,1,0,0,0,100,100,0,0,3,12,0,8,200,200,60,1
Style: Part,{F},44,&H00FFFFFF,&H00FFFFFF,&H000000E6,&H000000E6,1,0,0,0,100,100,0,0,3,12,0,8,70,70,50,1
Style: Next,{F},96,&H00FFFFFF,&H00FFFFFF,&H000000E6,&H000000E6,1,0,0,0,100,100,0,0,3,24,0,5,60,60,0,1
"""


def captions(story, timings, path):
    STYLES = (STYLES_WIDE if WIDE else STYLES_TALL).replace("{F}", FONT_NAME)
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{STYLES}
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = []
    t0 = 0.0
    rule_end = timings["scenes"][0]["duration"] + 1.2 if timings["scenes"] else 4
    lines.append(f"Dialogue: 2,{ass_time(0)},{ass_time(rule_end)},Rule,,0,0,0,,{{\\fad(150,300)}}"
                 f"{esc(wrap((story.get('hook') or story['rule']).upper(), 24))}")
    starts, acc = [], 0.0
    for sc in timings["scenes"]:
        starts.append(acc)
        acc += sc["duration"]
    for ch in story.get("chapters") or []:
        k = ch.get("scene", 0)
        if 0 < k < len(starts):  # chapter 1 already opens with the rule card
            lines.append(f"Dialogue: 3,{ass_time(starts[k])},{ass_time(starts[k] + 2.4)},Part,,0,0,0,,"
                         f"{{\\fad(200,300)}}{esc(ch.get('title', '')).upper()}")
    part, parts = story.get("part"), story.get("parts")
    total_t = sum(sc["duration"] for sc in timings["scenes"])
    if part and parts:
        # a small red "PART 2/3" badge after the rule card, and a big "PART 3 >" card at the end to send viewers on
        lines.append(f"Dialogue: 2,{ass_time(rule_end)},{ass_time(max(rule_end, total_t - 2.6))},Part,,0,0,0,,"
                     f"PART {part}/{parts}")
        if part < parts:
            lines.append(f"Dialogue: 3,{ass_time(max(0, total_t - 2.6))},{ass_time(total_t + 0.5)},Next,,0,0,0,,"
                         f"{{\\fad(120,0)\\fscx70\\fscy70\\t(0,200,\\fscx100\\fscy100)}}PART {part + 1} ➜\\N"
                         f"{{\\fs56}}ON THE CHANNEL")
        else:
            lines.append(f"Dialogue: 3,{ass_time(max(0, total_t - 2.2))},{ass_time(total_t + 0.5)},Part,,0,0,0,,"
                         f"{{\\fad(120,0)}}THE END")
    hot_words = {"never", "always", "every", "only", "nobody", "everyone", "forever", "died", "gone", "but",
                 "until", "then", "suddenly", "secret", "last", "first", "zero", "one"}
    for sc in timings["scenes"]:
        words = sc["words"]
        chunk = []
        for i, w in enumerate(words):
            chunk.append(w)
            end_chunk = len(chunk) == 3 or w["w"].endswith((".", "!", "?", ",")) or i == len(words) - 1
            if end_chunk:
                text = " ".join(x["w"] for x in chunk).upper()
                st = t0 + chunk[0]["start"]
                en = t0 + (words[i + 1]["start"] if i + 1 < len(words) else chunk[-1]["end"] + 0.25)
                style = "Hot" if any(re.sub(r"\W", "", x["w"].lower()) in hot_words for x in chunk) else "Cap"
                lines.append(f"Dialogue: 1,{ass_time(st)},{ass_time(en)},{style},,0,0,0,,"
                             f"{{\\fscx118\\fscy118\\t(0,90,\\fscx100\\fscy100)}}{esc(text)}")
                chunk = []
        t0 += sc["duration"]
    Path(path).write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


def render_3d(story, timings, story_path, vdir, out, fast, py):
    fdir = out / "frames"
    run([py, HERE / "animate.py", story_path, vdir / "timings.json", fdir] + (["--fast"] if fast else []))
    segs = []
    for i, sc in enumerate(timings["scenes"]):
        d = fdir / f"scene_{i:02d}"
        dur = sc["duration"] if not fast else min(sc["duration"], 0.5)
        flash = story["scenes"][i].get("effect") == "flash"
        vf = (f"[0]scale={W}:{H}[bg];[1]scale={W}:{H}:flags=lanczos[fg];[bg][fg]overlay=shortest=1,format=yuv420p"
              + (",fade=t=in:st=0:d=0.35:color=white" if flash else ""))
        seg = out / f"seg_{i:02d}.mp4"
        run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-framerate", FPS, "-i", d / "sky.png",
             "-framerate", FPS, "-i", d / "frame_%04d.png", "-filter_complex", vf, "-t", f"{dur:.3f}",
             "-r", FPS, "-c:v", "libx264", "-preset", "veryfast", "-crf", "17", seg])
        segs.append(seg)
    (out / "segs.txt").write_text("".join(f"file '{s.name}'\n" for s in segs))
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", out / "segs.txt", "-c", "copy",
         out / "video.mp4"])


def arg(name, default=None):
    for a in sys.argv:
        if a.startswith(f"--{name}="):
            return a.split("=", 1)[1]
    return default


def stage_prep(out, py, t):
    story_path = out / "story.json"
    if "--story" in sys.argv:
        shutil.copy(sys.argv[sys.argv.index("--story") + 1], story_path)
    if not story_path.exists():
        run([py, HERE / "write.py", story_path])
    t = step("story", t)
    vdir = out / "voice"
    if not (vdir / "timings.json").exists():
        run([py, HERE / "voice.py", story_path, vdir, os.environ.get("STORY_VOICE", "en-US-AndrewNeural")])
    return step("voice", t)


def stage_render(out, py, t, fast, shard=None):
    """style "cinema" (default): real 3D sets + realistic light + directed camera, rendered on several machines."""
    run([py, HERE / "animate.py", out / "story.json", out / "voice" / "timings.json", out / "frames", "--cinema"]
        + ([f"--shard={shard}"] if shard else []) + (["--fast"] if fast else []))
    return step("render", t)


def stage_assemble(out, py, t, fast, made="cinema"):
    story = json.loads((out / "story.json").read_text())
    vdir = out / "voice"
    timings = json.loads((vdir / "timings.json").read_text())
    if made == "cinema":
        run([py, HERE / "motion.py", out / "story.json", vdir / "timings.json", out / "video.mp4", "--frames",
             out / "frames"] + (["--fast"] if fast else []))
        t = step("compose", t)
    (out / "style.txt").write_text(made)
    pictures_ok = made == "pictures"
    total = (sum(sc["duration"] for sc in timings["scenes"]) if not fast else
             sum(min(sc["duration"], 1.5 if pictures_ok else 0.5) for sc in timings["scenes"]))
    # narration track with each scene's line padded to the scene length
    inputs, filt = [], []
    for i, sc in enumerate(timings["scenes"]):
        inputs += ["-i", vdir / sc["audio"]]
        filt.append(f"[{i}:a]aresample=44100,aformat=channel_layouts=mono,apad=whole_dur={sc['duration']:.3f}[a{i}]")
    filt.append("".join(f"[a{i}]" for i in range(len(timings["scenes"]))) + f"concat=n={len(timings['scenes'])}:v=0:a=1[v]")
    run(["ffmpeg", "-y", "-loglevel", "error"] + inputs + ["-filter_complex", ";".join(filt), "-map", "[v]",
                                                           out / "voice.wav"])
    run([py, HERE / "music.py", story.get("mood", "emotional"), f"{max(total, 5):.2f}", out / "music.wav"])
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", out / "voice.wav", "-i", out / "music.wav", "-filter_complex",
         "[1]volume=0.55[m];[m][0]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=350[duck];"
         "[0][duck]amix=inputs=2:duration=first:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[a]",
         "-map", "[a]", "-ar", "44100", out / "mix.wav"])
    t = step("audio", t)
    captions(story, timings, out / "captions.ass")
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", out / "video.mp4", "-i", out / "mix.wav",
         "-vf", f"ass={out / 'captions.ass'}", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
         "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart",
         out / "final.mp4"])
    t = step("final", t)
    tags = ["roblox", "roblox animation", "roblox story", "in this world", "animation", "story", "shorts"]
    sp = story.get("seo") or {}
    hashtags = " ".join(sp.get("hashtags") or ["#inthisworld", "#robloxanimation", "#shorts"])
    desc = (f"{sp.get('description') or story.get('description', '')}\n\n{story['rule']}\n\n"
            "An original Roblox-style animated story. New story every day - subscribe! 🔔\n\n" + hashtags)
    if sp.get("tags"):
        tags = list(sp["tags"])
    if story.get("part"):
        tags += [f"part {story['part']}"]
    meta = {"title": story["title"][:95], "description": desc, "tags": tags, "rule": story["rule"],
            "mood": story.get("mood"), "seconds": round(total, 1), "scenes": len(story["scenes"]),
            "series": story.get("series"), "part": story.get("part"), "parts": story.get("parts"),
            "series_name": story.get("series_name"), "long": bool(story.get("long"))}
    if story.get("chapters"):
        starts, acc = [], 0.0
        for sc in timings["scenes"]:
            starts.append(acc)
            acc += sc["duration"]
        meta["chapters"] = [{"t": round(starts[min(c.get("scene", 0), len(starts) - 1)], 1), "title": c.get("title", "")}
                            for c in story["chapters"]]
    (out / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False))
    print("FINAL", out / "final.mp4", meta["seconds"], "s", flush=True)


def main():
    """python build.py OUT [--stage=prep|render|assemble|all] [--shard=K/N] [--fast] [--story FILE]"""
    out = Path(sys.argv[1])
    fast = "--fast" in sys.argv
    out.mkdir(parents=True, exist_ok=True)
    py = sys.executable
    t = time.time()
    stage = arg("stage", "all")
    if stage in ("prep", "all"):
        t = stage_prep(out, py, t)
    if stage == "render":
        stage_render(out, py, t, fast, arg("shard"))
        return
    if stage == "assemble":
        stage_assemble(out, py, t, fast)
        return
    if stage != "all":
        return
    story_path = out / "story.json"
    story = json.loads(story_path.read_text())
    vdir = out / "voice"
    timings = json.loads((vdir / "timings.json").read_text())
    style = os.environ.get("STORY_STYLE", "cinema")
    made = None
    try:
        if style == "cinema":
            t = stage_render(out, py, t, fast)
            made = "cinema"
        elif style == "pictures":
            run([py, HERE / "draw.py", story_path, out / "pictures"])
            run([py, HERE / "motion.py", story_path, vdir / "timings.json", out / "pictures", out / "video.mp4"]
                + (["--fast"] if fast else []))
            made = "pictures"
        elif style == "anim":
            run([py, HERE / "draw.py", story_path, out / "pictures", "--backgrounds"])
            run([py, HERE / "animate.py", story_path, vdir / "timings.json", out / "frames", "--overlay"]
                + (["--fast"] if fast else []))
            run([py, HERE / "motion.py", story_path, vdir / "timings.json", out / "pictures", out / "video.mp4",
                 "--overlay", out / "frames"] + (["--fast"] if fast else []))
            made = "anim"
    except Exception as e:
        print(f"style {style} failed, using the simple 3D sets instead:", e, flush=True)
    if not made:
        render_3d(story, timings, story_path, vdir, out, fast, py)
        made = "3d"
    stage_assemble(out, py, t, fast, made)


if __name__ == "__main__":
    main()
