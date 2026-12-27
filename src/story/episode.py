"""Turn the new 16:9 long story into a full YouTube episode (8+ minutes when possible).

  python src/story/episode.py out_dir
Reads out_dir/final.mp4 (the exclusive long story, 1920x1080) + out_dir/meta.json, then adds up to two finished
Shorts series from the "library" GitHub release as bonus stories (vertical clips get a blurred 16:9 background),
with title cards in between. Writes out_dir/episode.mp4, out_dir/episode.json (title, description, chapters) and
out_dir/thumb.jpg.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent.parent
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
TARGET = 8 * 60 + 10  # 8+ minutes lets YouTube place ads in the middle of the video
ENC = ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "24",
       "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", "-movflags", "+faststart"]


def run(cmd):
    print("+", " ".join(map(str, cmd))[:300], flush=True)
    subprocess.run([str(c) for c in cmd], check=True)


def duration(p):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    return float(r.stdout.strip() or 0)


def font(size):
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def wrap(draw, text, f, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if draw.textlength(test, font=f) > width and cur:
            lines.append(cur)
            cur = w
        else:
            cur = test
    return lines + ([cur] if cur else [])


def card(path, top, big, seconds, out):
    """A 16:9 title card: a blurred still from the clip behind big white text, with silent audio."""
    bg = Image.new("RGB", (1920, 1080), (18, 18, 28))
    if path:
        still = Path(out) / "_still.jpg"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "3", "-i", str(path), "-frames:v", "1",
                        str(still)], check=False)
        if still.exists():
            im = Image.open(still).convert("RGB")
            s = max(1920 / im.width, 1080 / im.height)
            im = im.resize((int(im.width * s) + 1, int(im.height * s) + 1))
            bg = im.crop(((im.width - 1920) // 2, (im.height - 1080) // 2,
                          (im.width - 1920) // 2 + 1920, (im.height - 1080) // 2 + 1080))
            bg = bg.filter(ImageFilter.GaussianBlur(28)).point(lambda v: int(v * 0.45))
    d = ImageDraw.Draw(bg)
    f1, f2 = font(54), font(104)
    d.text((960, 380), top, font=f1, fill=(255, 210, 60), anchor="mm", stroke_width=4, stroke_fill="black")
    for i, line in enumerate(wrap(d, big, f2, 1600)[:3]):
        d.text((960, 520 + i * 125), line, font=f2, fill="white", anchor="mm", stroke_width=6, stroke_fill="black")
    img = Path(out) / f"_card{abs(hash(big)) % 10 ** 6}.png"
    bg.save(img)
    seg = Path(out) / f"_card{abs(hash(big)) % 10 ** 6}.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-loop", "1", "-t", f"{seconds}", "-i", img,
         "-f", "lavfi", "-t", f"{seconds}", "-i", "anullsrc=r=44100:cl=stereo", "-vf", "fps=24,format=yuv420p",
         *ENC, "-shortest", seg])
    return seg


def widen(src, dst):
    """A vertical Short in a 16:9 frame: sharp in the middle, blurred copy filling the sides."""
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-filter_complex",
         "[0:v]split[a][b];[a]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
         "boxblur=28:4,eq=brightness=-0.12[bg];[b]scale=-2:1080[fg];[bg][fg]overlay=(W-w)/2:0,fps=24[v]",
         "-map", "[v]", "-map", "0:a", *ENC, dst])


def bonus_series(out):
    """Finished Shorts series (all parts posted + saved in the library) that no episode has used yet."""
    try:
        state = json.loads((ROOT / "stories_state.json").read_text())
    except (OSError, ValueError):
        return []
    try:
        used = set(json.loads((ROOT / "episodes_state.json").read_text()).get("used_series", []))
    except (OSError, ValueError):
        used = set()
    r = subprocess.run(["gh", "release", "view", "library", "--json", "assets", "-q", ".assets[].name"],
                       capture_output=True, text=True)
    assets = set(r.stdout.split())
    series = {}
    for s in state.get("stories", []):
        if s.get("series") and s.get("part"):
            series.setdefault(s["series"], {"name": s.get("title", ""), "parts": {}, "ids": [], "n": 3})
            series[s["series"]]["parts"][int(s["part"])] = s
            series[s["series"]]["ids"].append(s.get("video_id"))
    ready = []
    for sid, info in series.items():
        n = max(info["parts"])
        names = [f"{sid}-p{k}.mp4" for k in range(1, 4)]
        if sid in used or len(info["parts"]) < 3 or not all(x in assets for x in names):
            continue
        name = re.sub(r"\s*\(part \d+\)\s*", "", info["parts"][1].get("title", ""), flags=re.I).strip()
        ready.append({"series": sid, "title": name, "files": names, "ids": info["ids"], "n": n})
    return ready[::-1]  # newest first


def main(out):
    out = Path(out)
    meta = json.loads((out / "meta.json").read_text())
    main_len = duration(out / "final.mp4")
    segs, chapters, t = [], [], 0.0
    norm = out / "_main.mp4"
    run(["ffmpeg", "-y", "-loglevel", "error", "-i", out / "final.mp4", "-vf", "scale=1920:1080,fps=24", *ENC, norm])
    segs.append(norm)
    for c in meta.get("chapters") or [{"t": 0, "title": "The story"}]:
        chapters.append((c["t"], c["title"]))
    t = main_len
    used = []
    for b in bonus_series(out):
        if t >= TARGET or len(used) >= 2:
            break
        bdir = out / ("_b_" + b["series"])
        bdir.mkdir(exist_ok=True)
        ok = subprocess.run(["gh", "release", "download", "library", "-D", str(bdir), "--clobber"]
                            + sum([["-p", f] for f in b["files"]], [])).returncode == 0
        if not ok:
            continue
        first = bdir / b["files"][0]
        cardseg = card(first, "BONUS STORY", b["title"], 3, out)
        segs.append(cardseg)
        chapters.append((t, f"Bonus: {b['title'][:60]}"))
        t += 3
        for k, f in enumerate(b["files"], 1):
            w = bdir / f"wide_{k}.mp4"
            widen(bdir / f, w)
            segs.append(w)
            if k > 1:
                chapters.append((t, f"Bonus part {k}"))
            t += duration(w)
        used.append(b)
    endc = card(out / "final.mp4", "THANKS FOR WATCHING", "Subscribe for a new story every day!", 4, out)
    segs.append(endc)
    lst = out / "_concat.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in segs))
    run(["ffmpeg", "-y", "-loglevel", "error", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy",
         "-movflags", "+faststart", out / "episode.mp4"])
    total = duration(out / "episode.mp4")

    # YouTube chapters: first at 0:00, at least 3, each 10 s or longer
    clean, last = [], -99
    for tt, name in sorted(chapters):
        if tt - last >= 10 or not clean:
            clean.append((0.0 if not clean else tt, name))
            last = tt
    stamp = lambda s: f"{int(s // 60)}:{int(s % 60):02d}"
    chap_txt = "\n".join(f"{stamp(tt)} {name}" for tt, name in clean) if len(clean) >= 3 else ""
    title = re.sub(r"\s+", " ", meta["title"]).strip()
    title = (title + (" | Full Story + Bonus" if used else " | Full Story"))[:100]
    md = meta.get("description", "")
    first = md.split("\n\n")[0]
    tags_line = next((ln for ln in md.splitlines()[::-1] if ln.startswith("#")), "#inthisworld #robloxanimation")
    desc = (f"{first}\n\n{meta.get('rule', '')}\n\n"
            "An original Roblox-style animated story - this one is exclusive to this video!"
            + ("".join(f"\n🎁 Bonus: {b['title']}" for b in used)) +
            (f"\n\nChapters:\n{chap_txt}" if chap_txt else "") +
            f"\n\nNew stories every day on the channel - subscribe! 🔔\n{tags_line}")
    ep = {"title": title, "description": desc[:4900], "tags": list(dict.fromkeys(meta.get("tags", []) + ["full story", "animated story"])),
          "rule": meta.get("rule"), "seconds": round(total, 1), "bonus": [
              {"series": b["series"], "title": b["title"], "ids": b["ids"]} for b in used]}
    (out / "episode.json").write_text(json.dumps(ep, indent=2, ensure_ascii=False))
    # the frame comes from the video before captions were burned in, so the thumbnail text stays clean
    thumbnail(out / "video.mp4" if (out / "video.mp4").exists() else out / "final.mp4", meta["title"], out / "thumb.jpg")
    print(f"EPISODE {total:.0f}s, {len(used)} bonus series", flush=True)


def thumbnail(video, title, dst):
    """1280x720: a striking frame from the story with the hook in huge letters."""
    still = dst.parent / "_thumb_src.jpg"
    d = duration(video)
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", f"{d * 0.42:.1f}", "-i", str(video),
                    "-frames:v", "1", str(still)], check=False)
    im = Image.open(still).convert("RGB").resize((1280, 720)) if still.exists() else Image.new("RGB", (1280, 720))
    im = Image.eval(im, lambda v: min(255, int(v * 1.08)))
    hook = re.sub(r"^in this world,?\s*", "", title, flags=re.I)
    hook = re.sub(r"[^\w\s'!?-]", "", hook).strip().upper()
    dr = ImageDraw.Draw(im)
    f = font(92)
    lines = wrap(dr, hook, f, 1180)[:3]
    y = 720 - 40 - len(lines) * 104
    for i, line in enumerate(lines):
        dr.text((640, y + i * 104), line, font=f, fill=(255, 230, 40), anchor="ma", stroke_width=8, stroke_fill="black")
    dr.text((40, 34), "IN THIS WORLD...", font=font(52), fill="white", stroke_width=5, stroke_fill="black")
    im.save(dst, quality=92)


if __name__ == "__main__":
    main(sys.argv[1])
