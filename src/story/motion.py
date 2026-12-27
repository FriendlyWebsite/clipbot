"""Turns the drawn pictures into a moving video: camera moves on every shot, cuts, punch zooms, shake,
scene transitions, weather/celebration effects and a soft vignette.

Usage: python src/story/motion.py story.json timings.json pictures_dir out.mp4 [--fast]
The video length matches the narration timings exactly (scene by scene), so captions and voice stay in sync.
"""
import os
import json
import math
import random
import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np

FPS = 24
OVER = 1.24      # pictures are prepared this much larger than the frame so the camera has room to move


def ease(t):
    return t * t * (3 - 2 * t)


def ease_out(t):
    return 1 - (1 - t) ** 3


class Shot:
    def __init__(self, path, move, W, H, rnd):
        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
        h, w = img.shape[:2]
        k = max(W * OVER / w, H * OVER / h)  # cover the (oversized) frame
        self.big = cv2.resize(img, (int(w * k + 0.5), int(h * k + 0.5)), interpolation=cv2.INTER_LANCZOS4)
        self.bh, self.bw = self.big.shape[:2]
        self.W, self.H = W, H
        self.move = move
        self.s0 = max(W / self.bw, H / self.bh)  # scale that shows the whole prepared picture
        self.rnd = rnd
        self.jit = [(rnd.uniform(-1, 1), rnd.uniform(-1, 1)) for _ in range(400)]

    def frame(self, t, sec, extra_shake=0.0):
        """t: 0..1 through the shot, sec: seconds since the shot started."""
        m = self.move
        zmax = OVER * 0.97
        cx, cy = 0.5, 0.45
        if m == "push_in":
            z = 1.0 + (0.16) * ease(t)
        elif m == "pull_out":
            z = 1.16 - 0.16 * ease(t)
        elif m in ("pan_left", "pan_right"):
            z = 1.16
            u = ease(t)
            cx = 0.5 + (0.5 - u if m == "pan_left" else u - 0.5) * 0.9
        elif m in ("tilt_up", "tilt_down"):
            z = 1.14
            u = ease(t)
            cy = 0.5 + (0.5 - u if m == "tilt_up" else u - 0.5) * 0.9
        elif m == "punch":
            z = 1.0 + 0.17 * ease_out(min(1.0, t / 0.12)) + 0.03 * t
            extra_shake = max(extra_shake, 10 * max(0.0, 1 - sec / 0.5))
        elif m == "shake":
            z = 1.08 + 0.06 * t
            extra_shake = max(extra_shake, 9)
        else:
            z = 1.0 + 0.1 * ease(t)
        z *= 1 + 0.006 * math.sin(sec * 2 * math.pi * 0.45)  # gentle "breathing" so nothing sits dead still
        z = max(1.0, min(zmax, z))
        s = self.s0 * z
        ww, wh = self.W / s, self.H / s  # visible window in picture pixels
        px = ww / 2 + (self.bw - ww) * cx
        py = wh / 2 + (self.bh - wh) * cy
        if extra_shake:
            j = self.jit[int(sec * FPS / 2) % len(self.jit)]
            px += j[0] * extra_shake / s
            py += j[1] * extra_shake / s
        px = min(max(px, ww / 2), self.bw - ww / 2)
        py = min(max(py, wh / 2), self.bh - wh / 2)
        M = np.float32([[s, 0, self.W / 2 - s * px], [0, s, self.H / 2 - s * py]])
        return cv2.warpAffine(self.big, M, (self.W, self.H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


class Particles:
    COLORS = {"confetti": [(239, 68, 68), (250, 204, 21), (34, 197, 94), (59, 130, 246), (168, 85, 247)],
              "money": [(34, 160, 80), (60, 190, 100)], "snow": [(255, 255, 255)], "rain": [(190, 215, 255)],
              "sparkle": [(255, 240, 150), (255, 255, 255)]}

    def __init__(self, kind, W, H, rnd):
        self.kind, self.W, self.H = kind, W, H
        n = {"rain": 140, "snow": 110, "confetti": 90, "money": 40, "sparkle": 45}.get(kind, 0)
        self.p = [[rnd.uniform(0, W), rnd.uniform(-H, H), rnd.uniform(0.6, 1.4), rnd.uniform(0, 6.28),
                   rnd.choice(self.COLORS.get(kind, [(255, 255, 255)]))] for _ in range(n)]
        self.k = W / 1080

    def draw(self, img, dt):
        k = self.k
        for q in self.p:
            x, y, sp, ph, col = q
            if self.kind == "rain":
                y += 2200 * k * sp * dt
                cv2.line(img, (int(x), int(y)), (int(x - 6 * k), int(y - 46 * k * sp)), col, max(1, int(2 * k)), cv2.LINE_AA)
            elif self.kind == "snow":
                y += 160 * k * sp * dt
                x += math.sin(ph + y / (90 * k)) * 0.8
                cv2.circle(img, (int(x), int(y)), max(2, int(6 * k * sp)), col, -1, cv2.LINE_AA)
            elif self.kind in ("confetti", "money"):
                y += (380 if self.kind == "confetti" else 260) * k * sp * dt
                ph += 6 * dt
                w = (14 if self.kind == "confetti" else 46) * k * abs(math.cos(ph)) + 2
                h = (22 if self.kind == "confetti" else 24) * k
                box = cv2.boxPoints(((x + 30 * math.sin(ph) * k, y), (w, h), math.degrees(ph) % 360))
                cv2.fillPoly(img, [box.astype(np.int32)], col, cv2.LINE_AA)
            elif self.kind == "sparkle":
                ph += 4 * dt * sp
                a = max(0.0, math.sin(ph))
                r = int(22 * k * a * sp)
                if r > 2:
                    cv2.line(img, (int(x - r), int(y)), (int(x + r), int(y)), col, max(1, int(3 * k)), cv2.LINE_AA)
                    cv2.line(img, (int(x), int(y - r)), (int(x), int(y + r)), col, max(1, int(3 * k)), cv2.LINE_AA)
            if y > self.H + 60:
                y -= self.H + 120
            if self.kind == "sparkle" and y < 0:
                y += self.H
            q[1], q[3] = y, ph


def vignette(W, H):
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    d = np.sqrt(((xx - W / 2) / (W / 2)) ** 2 + ((yy - H / 2) / (H / 2)) ** 2)
    v = np.clip(1.08 - 0.32 * d ** 2.2, 0.62, 1.0)
    return cv2.merge([(v * 255).astype(np.uint8)] * 3)


def shadow_sprite():
    m = np.zeros((120, 400), np.float32)
    cv2.ellipse(m, (200, 60), (170, 38), 0, 0, 360, 1.0, -1, cv2.LINE_AA)
    return cv2.GaussianBlur(m, (0, 0), 14)


def cover(img, W, H):
    h, w = img.shape[:2]
    k = max(W / w, H / h)
    img = cv2.resize(img, (int(w * k + 0.5), int(h * k + 0.5)), interpolation=cv2.INTER_LANCZOS4)
    y, x = (img.shape[0] - H) // 2, (img.shape[1] - W) // 2
    return np.ascontiguousarray(img[y:y + H, x:x + W])


def main_overlay(story, timings, pdir, odir, out, fast):
    """Animated 3D characters (transparent frames) composited onto AI-drawn backgrounds."""
    W, H = (540, 960) if fast else (1080, 1920)
    plan = {s["scene"]: s for s in json.loads((pdir / "shots.json").read_text())["shots"]}
    rnd = random.Random(11)
    vig = vignette(W, H)
    night = np.array([min(255, int(i * 0.55)) for i in range(256)], np.uint8)
    sprite = shadow_sprite()
    jit = [(rnd.uniform(-1, 1), rnd.uniform(-1, 1)) for _ in range(500)]
    bgs = {}
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "18", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    t_total, f_done, prev = 0.0, 0, None
    n_sc = len(story["scenes"])
    for i, sc in enumerate(story["scenes"]):
        dur = timings["scenes"][i]["duration"] if not fast else min(timings["scenes"][i]["duration"], 0.5)
        t_total += dur
        n = int(round(t_total * FPS)) - f_done
        f_done += n
        name = (plan.get(i) or plan[min(plan, key=lambda k: abs(k - i))])["file"]
        if name not in bgs:
            img = cv2.cvtColor(cv2.imread(str(pdir / name), cv2.IMREAD_COLOR), cv2.COLOR_BGR2RGB)
            bgs[name] = cover(img, W, H)
        bg = bgs[name]
        sd = odir / f"scene_{i:02d}"
        frames = sorted(sd.glob("frame_*.png"))
        feet = json.loads((sd / "feet.json").read_text()) if (sd / "feet.json").exists() else []
        effect = sc.get("effect", "none")
        parts = Particles(effect, W, H, rnd) if effect in Particles.COLORS else None
        twist = i == n_sc - 2
        last = i == n_sc - 1
        for f in range(n):
            u = f / max(1, n - 1)
            sec = f / FPS
            img = bg.copy()
            row = feet[min(f, len(feet) - 1)] if feet else []
            for fx, fy, rw, lift in row:  # soft ground shadow under each character
                hw = max(6, int(rw * W * 0.95 * (1 - min(0.6, lift * 0.25))))
                hh = max(3, int(hw * 0.28))
                x0, y0 = int(fx * W) - hw, int(fy * H) - hh
                if x0 >= W or y0 >= H or x0 + 2 * hw <= 0 or y0 + 2 * hh <= 0:
                    continue
                m = cv2.resize(sprite, (2 * hw, 2 * hh))
                xa, ya = max(0, x0), max(0, y0)
                xb, yb = min(W, x0 + 2 * hw), min(H, y0 + 2 * hh)
                mm = m[ya - y0:yb - y0, xa - x0:xb - x0, None] * (0.5 * (1 - min(0.7, lift * 0.3)))
                roi = img[ya:yb, xa:xb].astype(np.float32)
                img[ya:yb, xa:xb] = (roi * (1 - mm)).astype(np.uint8)
            if frames:
                fg = cv2.imread(str(frames[min(f, len(frames) - 1)]), cv2.IMREAD_UNCHANGED)
                if fg.shape[1] != W:
                    fg = cv2.resize(fg, (W, H), interpolation=cv2.INTER_LINEAR)
                a = fg[:, :, 3:4].astype(np.float32) / 255
                rgb = cv2.cvtColor(fg[:, :, :3], cv2.COLOR_BGR2RGB).astype(np.float32)
                img = (img.astype(np.float32) * (1 - a) + rgb * a).astype(np.uint8)
            # camera: gentle push, punch on the twist, pull back on the ending, shake for shocks
            if twist:
                z = 1.0 + 0.12 * ease_out(min(1.0, u / 0.12)) + 0.02 * u
                shake = 9 * max(0.0, 1 - sec / 0.6)
            elif last:
                z = 1.08 - 0.08 * ease(u)
                shake = 0
            else:
                z = 1.0 + (0.07 if i % 2 == 0 else 0.05) * ease(u)
                shake = 0
            if effect == "shake":
                shake = max(shake, 8)
            z *= 1 + 0.004 * math.sin(sec * 2 * math.pi * 0.45)
            jx, jy = jit[int(sec * FPS / 2) % len(jit)] if shake else (0, 0)
            cx, cy = W / 2 + jx * shake, H * 0.55 + jy * shake
            M = np.float32([[z, 0, cx - z * cx], [0, z, cy - z * cy]])
            img = cv2.warpAffine(img, M, (W, H), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
            if effect == "night" and sc.get("setting") != "city_night":
                img = cv2.LUT(img, night)
                img[:, :, 2] = cv2.add(img[:, :, 2], 18)
            if parts:
                parts.draw(img, 1 / FPS)
            img = cv2.multiply(img, vig, scale=1 / 255)
            if f < 5 and prev is not None and i > 0:
                img = cv2.addWeighted(prev, 1 - (f + 1) / 6, img, (f + 1) / 6, 0)
            if effect == "flash" and f < 8:
                img = cv2.addWeighted(img, f / 8, np.full_like(img, 255), 1 - f / 8, 0)
            if last and f >= n - 12:
                img = cv2.addWeighted(img, (n - f) / 12, np.zeros_like(img), 1 - (n - f) / 12, 0)
            ff.stdin.write(img.tobytes())
            prev = img
        print(f"scene {i}: {n} frames composited", flush=True)
    ff.stdin.close()
    if ff.wait() != 0:
        raise SystemExit("video encoding failed")


def main_frames(story, timings, fdir, out, fast):
    """Finished 3D frames (camera, light and weather already rendered): upscale, transitions, vignette, encode."""
    W, H = (540, 960) if fast else (1080, 1920)
    if os.environ.get("STORY_ASPECT") == "wide":
        W, H = H, W
    vig = vignette(W, H)
    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "18", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    t_total, f_done, prev, missing, total = 0.0, 0, None, 0, 0
    n_sc = len(story["scenes"])
    for i, sc in enumerate(story["scenes"]):
        dur = timings["scenes"][i]["duration"] if not fast else min(timings["scenes"][i]["duration"], 0.5)
        t_total += dur
        n = int(round(t_total * FPS)) - f_done
        f_done += n
        total += n
        frames = sorted((fdir / f"scene_{i:02d}").glob("frame_*.*"))
        bynum = {}
        for fp in frames:
            try:
                bynum[int(fp.stem.split("_")[-1])] = fp
            except ValueError:
                pass
        nums = sorted(bynum)
        effect = sc.get("effect", "none")
        last = i == n_sc - 1
        for f in range(n):
            if frames:
                # use the frame with this exact number so voice and mouths stay in sync; if a machine ran out of
                # time and a few frames are missing, hold the nearest earlier one (or the first one) instead
                k = f + 1
                if k not in bynum:
                    missing += 1
                    lower = [x for x in nums if x < k]
                    k = lower[-1] if lower else nums[0]
                img = cv2.imread(str(bynum[k] if bynum else frames[min(f, len(frames) - 1)]), cv2.IMREAD_COLOR)
                img = cv2.cvtColor(cv2.resize(img, (W, H), interpolation=cv2.INTER_LANCZOS4), cv2.COLOR_BGR2RGB)
            else:
                missing += 1
                img = prev.copy() if prev is not None else np.zeros((H, W, 3), np.uint8)
            img = cv2.multiply(img, vig, scale=1 / 255)
            if f < 3 and prev is not None and i > 0:
                img = cv2.addWeighted(prev, 1 - (f + 1) / 4, img, (f + 1) / 4, 0)
            if effect == "flash" and f < 8:
                img = cv2.addWeighted(img, f / 8, np.full_like(img, 255), 1 - f / 8, 0)
            if last and f >= n - 12:
                img = cv2.addWeighted(img, (n - f) / 12, np.zeros_like(img), 1 - (n - f) / 12, 0)
            ff.stdin.write(img.tobytes())
            prev = img
        print(f"scene {i}: {len(frames)} frames rendered, {n} used", flush=True)
    ff.stdin.close()
    if missing:
        print(f"note: {missing} of {total} frames were missing and were held from neighbours", flush=True)
    if ff.wait() != 0 or missing > max(24, total // 4):
        raise SystemExit(f"video failed (missing frames: {missing})")


def main():
    story = json.loads(Path(sys.argv[1]).read_text())
    if "--frames" in sys.argv:
        k = sys.argv.index("--frames")
        return main_frames(story, json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[k + 1]),
                           Path(sys.argv[3]), "--fast" in sys.argv)
    if "--overlay" in sys.argv:
        k = sys.argv.index("--overlay")
        return main_overlay(story, json.loads(Path(sys.argv[2]).read_text()), Path(sys.argv[3]),
                            Path(sys.argv[k + 1]), Path(sys.argv[4]), "--fast" in sys.argv)
    timings = json.loads(Path(sys.argv[2]).read_text())
    pdir = Path(sys.argv[3])
    out = Path(sys.argv[4])
    fast = "--fast" in sys.argv
    W, H = (540, 960) if fast else (1080, 1920)
    plan = json.loads((pdir / "shots.json").read_text())["shots"]
    by_scene = {}
    for s in plan:
        by_scene.setdefault(s["scene"], []).append(s)
    rnd = random.Random(11)
    vig = vignette(W, H)
    night = np.array([min(255, int(i * 0.55)) for i in range(256)], np.uint8)

    ff = subprocess.Popen(["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24",
                           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-preset", "veryfast",
                           "-crf", "18", "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    t_total, f_done, prev = 0.0, 0, None
    n_sc = len(story["scenes"])
    for i, sc in enumerate(story["scenes"]):
        dur = timings["scenes"][i]["duration"] if not fast else min(timings["scenes"][i]["duration"], 1.5)
        t_total += dur
        n = int(round(t_total * FPS)) - f_done        # cumulative rounding keeps audio and video in sync
        f_done += n
        shots = by_scene.get(i) or by_scene.get(max(k for k in by_scene if k <= i) if any(k <= i for k in by_scene) else min(by_scene))
        # each shot gets at least ~1.1 s; drop extra shots in very short scenes
        keep = max(1, min(len(shots), int(n / (FPS * 1.1))))
        shots = shots[:keep]
        objs = []
        for s in shots:
            move = s.get("move", "push_in")
            if i == n_sc - 2 and s is shots[0] and move not in ("punch", "shake"):
                move = "punch"   # make the twist land
            objs.append(Shot(pdir / s["file"], move, W, H, rnd))
        effect = sc.get("effect", "none")
        parts = Particles(effect, W, H, rnd) if effect in Particles.COLORS else None
        cuts = [round(n * k / len(objs)) for k in range(len(objs) + 1)]
        for f in range(n):
            si = max(k for k in range(len(objs)) if cuts[k] <= f)
            fl = f - cuts[si]
            ln = max(1, cuts[si + 1] - cuts[si])
            img = objs[si].frame(fl / ln, fl / FPS, 8 if effect == "shake" else 0.0)
            if effect == "night":
                img = cv2.LUT(img, night)
                img[:, :, 2] = cv2.add(img[:, :, 2], 18)
            if parts:
                parts.draw(img, 1 / FPS)
            img = cv2.multiply(img, vig, scale=1 / 255)
            if f < 5 and prev is not None and i > 0:      # quick blend from the previous scene
                img = cv2.addWeighted(prev, 1 - (f + 1) / 6, img, (f + 1) / 6, 0)
            if effect == "flash" and f < 8:
                img = cv2.addWeighted(img, f / 8, np.full_like(img, 255), 1 - f / 8, 0)
            if i == n_sc - 1 and f >= n - 12:              # soft fade at the very end
                img = cv2.addWeighted(img, (n - f) / 12, np.zeros_like(img), 1 - (n - f) / 12, 0)
            ff.stdin.write(img.tobytes())
            prev = img
        print(f"scene {i}: {len(objs)} shot(s), {n} frames", flush=True)
    ff.stdin.close()
    if ff.wait() != 0:
        raise SystemExit("video encoding failed")


if __name__ == "__main__":
    main()
