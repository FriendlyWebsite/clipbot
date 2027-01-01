"""Blocky (Roblox-style) 3D animator for story Shorts. Runs headless with Blender's Python module (bpy).

Usage: python src/story/animate.py story.json timings.json out_dir [--fast]
  story.json   : the story (characters + scenes), see write.py
  timings.json : {"scenes": [{"duration": seconds}, ...]}
Writes out_dir/scene_XX/frame_####.png (transparent background) + out_dir/scene_XX/sky.png
"""
import hashlib
import json
import math
import os
import random
import sys
from pathlib import Path

import bpy
from PIL import Image, ImageDraw, ImageFont

FPS = 24
W, H = 1080, 1920
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
TEX = Path("/tmp/story_tex")
TEX.mkdir(exist_ok=True)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from animate_vocab import ACTIONS, EMOTIONS, SETTINGS  # noqa: E402


# ---------------------------------------------------------------- helpers
def hex2rgba(h, default=(0.8, 0.8, 0.8, 1)):
    try:
        h = str(h).lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
        return (r ** 2.2, g ** 2.2, b ** 2.2, 1)  # sRGB -> linear
    except (ValueError, IndexError):
        return default


_MATS = {}


def mat(color, name=None):
    key = (name or "") + str(color)
    if key in _MATS:
        return _MATS[key]
    rgba = hex2rgba(color) if isinstance(color, str) else color
    m = bpy.data.materials.new(name or f"m{len(_MATS)}")
    m.use_nodes = True
    bs = m.node_tree.nodes["Principled BSDF"]
    bs.inputs["Base Color"].default_value = rgba
    bs.inputs["Roughness"].default_value = 0.42
    m.diffuse_color = rgba
    _MATS[key] = m
    return m


def img_mat(path, name):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    tex = nt.nodes.new("ShaderNodeTexImage")
    tex.image = bpy.data.images.load(str(path))
    tex.interpolation = "Closest" if "studs" in name else "Linear"
    nt.links.new(tex.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    return m


def box(name, size, loc, color, parent=None, bevel=0.0, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        mod = o.modifiers.new("bev", "BEVEL")
        mod.width = bevel
        mod.segments = 2
    o.data.materials.append(mat(color) if not isinstance(color, bpy.types.Material) else color)
    if parent:
        set_parent(o, parent)
    return o


def cyl(name, r, depth, loc, color, parent=None, rot=(0, 0, 0), verts=24):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=r, depth=depth, location=loc, rotation=rot)
    o = bpy.context.object
    o.name = name
    o.data.materials.append(mat(color))
    if parent:
        set_parent(o, parent)
    return o


def sphere(name, r, loc, color, parent=None, scale=(1, 1, 1)):
    bpy.ops.mesh.primitive_uv_sphere_add(radius=r, location=loc, segments=24, ring_count=12)
    o = bpy.context.object
    o.name = name
    o.scale = scale
    o.data.materials.append(mat(color))
    bpy.ops.object.shade_smooth()
    if parent:
        set_parent(o, parent)
    return o


def empty(name, loc=(0, 0, 0), parent=None):
    o = bpy.data.objects.new(name, None)
    bpy.context.scene.collection.objects.link(o)
    o.location = loc
    if parent:
        set_parent(o, parent)
    return o


def set_parent(child, parent):
    bpy.context.view_layer.update()  # make sure world positions are calculated before re-parenting
    mw = child.matrix_world.copy()
    child.parent = parent
    child.matrix_world = mw


def text_texture(text, path, fg=(255, 255, 255, 255), bg=(0, 0, 0, 0), size=(512, 256), outline=True):
    im = Image.new("RGBA", size, bg)
    d = ImageDraw.Draw(im)
    fs = 120
    while fs > 20:
        f = ImageFont.truetype(FONT, fs)
        bb = d.multiline_textbbox((0, 0), text, font=f, align="center")
        if bb[2] - bb[0] < size[0] * 0.9 and bb[3] - bb[1] < size[1] * 0.85:
            break
        fs -= 6
    bb = d.multiline_textbbox((0, 0), text, font=f, align="center")
    x = (size[0] - (bb[2] - bb[0])) / 2 - bb[0]
    y = (size[1] - (bb[3] - bb[1])) / 2 - bb[1]
    d.multiline_text((x, y), text, font=f, fill=fg, align="center",
                     stroke_width=max(2, fs // 12) if outline else 0, stroke_fill=(0, 0, 0, 255))
    im.save(path)
    return path


def plane_with_texture(name, path, w, h, loc, parent=None, rot=(math.pi / 2, 0, 0)):
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.name = name
    o.scale = (w, h, 1)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    o.data.materials.append(img_mat(path, name))
    if parent:
        set_parent(o, parent)
    return o


# ---------------------------------------------------------------- faces
def face_texture(emotion, skin, variant="", glasses=False):
    path = TEX / f"face_{emotion}_{variant}_{skin.lstrip('#')}{'_g' if glasses else ''}.png"
    if path.exists():
        return path
    S = 256
    sk = tuple(int(skin.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4)) if len(skin.lstrip("#")) == 6 else (245, 205, 160)
    im = Image.new("RGB", (S, S), sk)
    d = ImageDraw.Draw(im)
    k = (25, 25, 25)
    e = emotion
    ey = 105
    if variant == "blink" and e not in ("sleeping",):
        d.line((70, ey, 104, ey + 2), fill=k, width=8)
        d.line((152, ey + 2, 186, ey), fill=k, width=8)
    elif e in ("sleeping",):
        d.line((70, ey, 105, ey), fill=k, width=8)
        d.line((151, ey, 186, ey), fill=k, width=8)
    elif e in ("laughing", "happy") and e == "laughing":
        d.arc((68, ey - 18, 108, ey + 18), 200, 340, fill=k, width=8)
        d.arc((148, ey - 18, 188, ey + 18), 200, 340, fill=k, width=8)
    elif e == "shocked":
        d.ellipse((66, ey - 24, 106, ey + 24), fill=(255, 255, 255), outline=k, width=6)
        d.ellipse((150, ey - 24, 190, ey + 24), fill=(255, 255, 255), outline=k, width=6)
        d.ellipse((80, ey - 8, 92, ey + 8), fill=k)
        d.ellipse((164, ey - 8, 176, ey + 8), fill=k)
    elif e == "love":
        for cx in (86, 170):
            d.polygon([(cx - 18, ey - 6), (cx, ey + 18), (cx + 18, ey - 6), (cx + 10, ey - 16), (cx, ey - 8),
                       (cx - 10, ey - 16)], fill=(220, 40, 60))
    elif e == "smug" or e == "evil":
        d.rectangle((68, ey - 4, 104, ey + 10), fill=k)
        d.rectangle((152, ey - 4, 188, ey + 10), fill=k)
    else:
        d.ellipse((72, ey - 20, 98, ey + 20), fill=k)
        d.ellipse((158, ey - 20, 184, ey + 20), fill=k)
        d.ellipse((78, ey - 13, 87, ey - 4), fill=(255, 255, 255))
        d.ellipse((164, ey - 13, 173, ey - 4), fill=(255, 255, 255))
    # brows
    if e in ("angry", "evil"):
        d.line((64, ey - 40, 104, ey - 24), fill=k, width=9)
        d.line((192, ey - 40, 152, ey - 24), fill=k, width=9)
    elif e in ("sad", "crying", "worried", "scared"):
        d.line((64, ey - 26, 104, ey - 40), fill=k, width=8)
        d.line((192, ey - 26, 152, ey - 40), fill=k, width=8)
    # mouth
    my = 175
    if variant == "talk":
        wide = 34 if e in ("happy", "laughing", "love", "shocked", "scared") else 26
        d.ellipse((128 - wide, my - 18, 128 + wide, my + 26), fill=k)
        d.ellipse((128 - wide + 10, my + 6, 128 + wide - 10, my + 24), fill=(200, 60, 70))
    elif e in ("happy", "love"):
        d.chord((80, my - 40, 176, my + 30), 0, 180, fill=k)
        d.chord((96, my - 6, 160, my + 26), 0, 180, fill=(200, 60, 70))
    elif e == "laughing":
        d.chord((74, my - 46, 182, my + 40), 0, 180, fill=k)
        d.chord((98, my + 2, 158, my + 36), 0, 180, fill=(200, 60, 70))
    elif e in ("sad", "crying"):
        d.arc((88, my - 4, 168, my + 50), 200, 340, fill=k, width=8)
    elif e in ("shocked", "scared"):
        d.ellipse((108, my - 22, 148, my + 28), fill=k)
    elif e == "angry":
        d.line((92, my + 6, 164, my + 6), fill=k, width=9)
    elif e in ("smug", "evil"):
        d.arc((96, my - 40, 176, my + 14), 20, 150, fill=k, width=8)
    elif e == "worried":
        d.line((96, my + 4, 116, my - 4), fill=k, width=7)
        d.line((116, my - 4, 140, my + 6), fill=k, width=7)
        d.line((140, my + 6, 160, my - 2), fill=k, width=7)
    elif e == "sleeping":
        d.ellipse((118, my - 8, 138, my + 12), outline=k, width=6)
    else:  # neutral: classic little smile
        d.arc((90, my - 40, 166, my + 10), 30, 150, fill=k, width=8)
    if e == "crying":
        d.rectangle((80, ey + 20, 92, 230), fill=(80, 160, 255))
        d.rectangle((164, ey + 20, 176, 230), fill=(80, 160, 255))
    if e == "scared":
        d.ellipse((196, 40, 220, 76), fill=(120, 190, 255))
    if glasses:  # see-through frames: the eyes stay visible
        d.rounded_rectangle((58, ey - 32, 112, ey + 30), 10, outline=(25, 25, 25), width=7)
        d.rounded_rectangle((144, ey - 32, 198, ey + 30), 10, outline=(25, 25, 25), width=7)
        d.line((112, ey - 6, 144, ey - 6), fill=(25, 25, 25), width=6)
    im.save(path)
    return path


# ---------------------------------------------------------------- characters
class Character:
    def __init__(self, spec, emotion):
        self.id = spec.get("id", "x")
        skin = spec.get("skin", "#f5cda0")
        shirt = spec.get("shirt", "#3b82f6")
        pants = spec.get("pants", "#1f2937")
        hair = spec.get("hair", "#3b2314")
        style = spec.get("hair_style", "short")
        self.scale = float(spec.get("size", 1.0))
        self.root = empty(f"{self.id}_root")
        self.body = empty(f"{self.id}_body", (0, 0, 0), self.root)
        b = self.body
        # legs
        self.hip_l = empty(f"{self.id}_hipL", (-0.5, 0, 2), b)
        self.hip_r = empty(f"{self.id}_hipR", (0.5, 0, 2), b)
        box(f"{self.id}_legL", (0.96, 0.96, 2), (-0.5, 0, 1), pants, self.hip_l, 0.04)
        box(f"{self.id}_legR", (0.96, 0.96, 2), (0.5, 0, 1), pants, self.hip_r, 0.04)
        # torso
        self.torso = empty(f"{self.id}_torso", (0, 0, 2), b)
        box(f"{self.id}_chest", (2, 1, 2), (0, 0, 3), shirt, self.torso, 0.05)
        # arms
        self.sh_l = empty(f"{self.id}_shL", (-1.5, 0, 3.8), self.torso)
        self.sh_r = empty(f"{self.id}_shR", (1.5, 0, 3.8), self.torso)
        sleeve = spec.get("sleeves", "skin")
        arm_col = skin if sleeve == "skin" else shirt
        box(f"{self.id}_armL", (0.96, 0.96, 2), (-1.5, 0, 2.95), arm_col, self.sh_l, 0.04)
        box(f"{self.id}_armR", (0.96, 0.96, 2), (1.5, 0, 2.95), arm_col, self.sh_r, 0.04)
        # head
        self.neck = empty(f"{self.id}_neck", (0, 0, 4), self.torso)
        hd = box(f"{self.id}_head", (1.25, 1.25, 1.2), (0, 0, 4.62), skin, self.neck, 0.12)
        self.head = hd
        emo = emotion if emotion in EMOTIONS else "neutral"
        self.faces = {}
        for v in ("", "blink", "talk"):
            ft = face_texture(emo, skin, v, spec.get("accessory") == "glasses")
            self.faces[v] = plane_with_texture(f"{self.id}_face{v}", ft, 1.12, 1.08, (0, -0.64, 4.62), self.neck)
        # hair
        if style == "short":
            box(f"{self.id}_hair", (1.32, 1.32, 0.42), (0, 0.02, 5.18), hair, self.neck, 0.08)
        elif style == "long":
            box(f"{self.id}_hair", (1.34, 1.34, 0.42), (0, 0.02, 5.18), hair, self.neck, 0.08)
            box(f"{self.id}_hairback", (1.34, 0.4, 1.6), (0, 0.55, 4.4), hair, self.neck, 0.06)
        elif style == "cap":
            box(f"{self.id}_cap", (1.34, 1.34, 0.4), (0, 0.0, 5.2), hair, self.neck, 0.06)
            box(f"{self.id}_brim", (1.3, 0.7, 0.1), (0, -0.85, 5.04), hair, self.neck)
        elif style == "spiky":
            for i, x in enumerate((-0.4, 0, 0.4)):
                bpy.ops.mesh.primitive_cone_add(vertices=4, radius1=0.35, depth=0.7, location=(x, 0, 5.5))
                c = bpy.context.object
                c.data.materials.append(mat(hair))
                set_parent(c, self.neck)
        elif style == "bun":
            box(f"{self.id}_hair", (1.32, 1.32, 0.4), (0, 0.02, 5.18), hair, self.neck, 0.08)
            sphere(f"{self.id}_bun", 0.38, (0, 0.2, 5.6), hair, self.neck)
        accessory = spec.get("accessory")
        if accessory == "crown":
            cyl(f"{self.id}_crown", 0.55, 0.4, (0, 0, 5.55), "#f5c518", self.neck, verts=8)
        elif accessory == "halo":
            bpy.ops.mesh.primitive_torus_add(major_radius=0.55, minor_radius=0.07, location=(0, 0, 5.8))
            t = bpy.context.object
            t.data.materials.append(mat("#ffe066"))
            set_parent(t, self.neck)
        elif accessory == "horns":
            for x in (-0.45, 0.45):
                bpy.ops.mesh.primitive_cone_add(radius1=0.15, depth=0.5, location=(x, 0, 5.45))
                c = bpy.context.object
                c.data.materials.append(mat("#b91c1c"))
                set_parent(c, self.neck)
        self.neck.scale = (1.22, 1.22, 1.22)  # cartoon proportions: bigger head
        self.root.scale = (self.scale,) * 3

    def place(self, x, y=0.0, facing=0.0):
        self.root.location = (x, y, 0)
        self.root.rotation_euler = (0, 0, facing)

    def key(self, obj, path, frame, value):
        if path == "rotation_euler":
            obj.rotation_euler = value
        elif path == "location":
            obj.location = value
        elif path == "scale":
            obj.scale = value
        obj.keyframe_insert(path, frame=frame)


OVERLAY = False  # set per render: characters on AI backgrounds keep their faces towards the camera


def angle_of(facing):
    return {"camera": 0.0, "left": -math.pi / 2, "right": math.pi / 2, "away": math.pi * 0.45,  # never a full back view: keep the face readable
            "each_other": 0.0}.get(facing, 0.0)


def animate(ch, action, n, x0, x1, facing, partner_dx=0.0, y0=0.0, y1=0.0):
    """Keyframe one action over n frames. x0 -> x1 (and y0 -> y1) is the walk path."""
    k = ch.key
    step = 1
    for f in range(1, n + 2, step):
        t = (f - 1) / FPS
        u = (f - 1) / max(1, n)
        sw = math.sin(t * 2 * math.pi * 1.6)
        x = x0 + (x1 - x0) * u if action in ("walk", "run", "push", "carry") else x0
        z = 0.0
        arm_l = arm_r = leg_l = leg_r = 0.0
        arm_lz = arm_rz = 0.0
        body_rx = 0.0
        head_rx = 0.0
        sc = 1.0
        face = facing
        if action in ("walk", "push", "carry"):
            leg_l, leg_r = 0.55 * sw, -0.55 * sw
            arm_l, arm_r = -0.5 * sw, 0.5 * sw
            if action == "push":
                arm_l = arm_r = -1.5
            if action == "carry":
                arm_l = arm_r = -1.2
            if x1 != x0:
                turn = 0.95 if OVERLAY else math.pi / 2
                face = turn if x1 > x0 else -turn
            elif y1 != y0:
                face = 0.0
        elif action == "run":
            s2 = math.sin(t * 2 * math.pi * 2.8)
            leg_l, leg_r = 0.9 * s2, -0.9 * s2
            arm_l, arm_r = -0.9 * s2, 0.9 * s2
            z = abs(s2) * 0.25
            body_rx = -0.15
            if x1 != x0:
                turn = 0.95 if OVERLAY else math.pi / 2
                face = turn if x1 > x0 else -turn
        elif action == "jump":
            ph = (t * 1.2) % 1.0
            z = max(0.0, math.sin(ph * math.pi)) * 2.2
            arm_l = arm_r = -2.6 if z > 0.3 else -0.3
            leg_l, leg_r = (-0.4, 0.4) if z > 0.3 else (0, 0)
        elif action == "wave":
            arm_r = -2.8
            arm_rz = 0.35 * math.sin(t * 2 * math.pi * 2)
        elif action == "point":
            arm_r = -1.55
        elif action in ("cry",):
            head_rx = 0.35
            arm_l = arm_r = -1.9
            arm_lz, arm_rz = -0.5, 0.5
            z = 0.05 * abs(math.sin(t * 8))
        elif action in ("laugh", "celebrate"):
            z = abs(math.sin(t * 2 * math.pi * 2)) * (0.6 if action == "celebrate" else 0.25)
            arm_l = arm_r = -2.7 if action == "celebrate" else -0.4
            arm_lz, arm_rz = (0.3, -0.3)
            head_rx = -0.2 * abs(math.sin(t * 9))
        elif action == "shocked":  # a quick flinch back, hands come up to the chest, then settle
            jolt = min(1.0, u * 7)
            settle = 1.0 - 0.35 * min(1.0, max(0.0, u - 0.35) * 2)
            arm_l = arm_r = -1.35 * jolt * settle
            arm_lz, arm_rz = -0.35 * jolt, 0.35 * jolt
            body_rx = -0.18 * jolt * settle
            head_rx = -0.12 * jolt
            z = 0.25 * math.sin(min(1.0, u * 5) * math.pi)
        elif action == "scared":  # hands held close, trembling, one small step back
            jolt = min(1.0, u * 5)
            arm_l = arm_r = -1.6 * jolt
            arm_lz, arm_rz = -0.55 * jolt, 0.55 * jolt
            body_rx = 0.1 * jolt
            z = 0.03 * math.sin(t * 40)
            x = x0 - 0.5 * jolt * (1 if x0 >= 0 else -1) * -1
        elif action == "sit":
            leg_l = leg_r = -1.57
            z = -1.0
        elif action == "kneel":
            leg_l, leg_r = -1.57, 0.0
            z = -1.0
            body_rx = 0.15
        elif action in ("fall", "lie_down"):
            fall = min(1.0, u * 3) if action == "fall" else 1.0
            body_rx = -1.57 * fall
            z = 0.5 * fall
            arm_l = arm_r = -0.3
        elif action == "sleep":
            body_rx = -1.57
            z = 0.55 + 0.03 * math.sin(t * 2)
        elif action == "dance":
            arm_l = -2.6 * (0.5 + 0.5 * sw)
            arm_r = -2.6 * (0.5 - 0.5 * sw)
            z = abs(sw) * 0.3
            face = facing + 0.35 * math.sin(t * 2 * math.pi * 0.8)
        elif action == "hug":
            arm_l = arm_r = -1.5
            arm_lz, arm_rz = -0.5, 0.5
            x = x0 + partner_dx * min(1.0, u * 2.5)
        elif action == "talk":  # both hands gesture a little, head nods, weight shifts
            head_rx = 0.08 * math.sin(t * 2 * math.pi * 1.7)
            arm_r = -0.35 - 0.45 * max(0.0, math.sin(t * 3.1))
            arm_l = -0.15 - 0.35 * max(0.0, math.sin(t * 2.3 + 1.7))
            arm_rz, arm_lz = 0.15, 0.1
            face = facing + 0.08 * math.sin(t * 1.3)
        elif action == "think":
            arm_r = -2.2
            arm_rz = 0.9
            head_rx = -0.15
        elif action == "angry":
            arm_l = arm_r = -0.2
            arm_lz, arm_rz = 0.25, -0.25
            z = 0.03 * abs(math.sin(t * 30))
            body_rx = 0.12
        elif action == "float":
            z = 1.2 + 0.4 * math.sin(t * 2.5)
            arm_lz, arm_rz = 0.5, -0.5
        elif action == "shrink":
            sc = 1.0 - 0.6 * min(1.0, u * 1.5)
        elif action == "grow":
            sc = 1.0 + 0.8 * min(1.0, u * 1.5)
        elif action == "vanish":
            sc = max(0.001, 1.0 - min(1.0, max(0.0, u - 0.4) * 2.5))
        elif action == "appear":
            sc = max(0.001, min(1.0, u * 2.5))
        else:  # idle / glow: breathing, a small weight shift and the odd glance around
            z = 0.03 * math.sin(t * 2.2)
            arm_l = 0.06 * math.sin(t * 2.2)
            arm_r = -arm_l
            head_rx = 0.04 * math.sin(t * 0.9)
            face = facing + 0.12 * math.sin(t * 0.7)
        base = ch.scale
        y = y0 + (y1 - y0) * u if action in ("walk", "run", "push", "carry") else y0
        k(ch.root, "location", f, (x, y, 0))
        k(ch.root, "rotation_euler", f, (0, 0, face))
        k(ch.root, "scale", f, (base * sc,) * 3)
        k(ch.body, "location", f, (0, 0, z))
        k(ch.body, "rotation_euler", f, (body_rx, 0, 0))
        k(ch.hip_l, "rotation_euler", f, (leg_l, 0, 0))
        k(ch.hip_r, "rotation_euler", f, (leg_r, 0, 0))
        k(ch.sh_l, "rotation_euler", f, (arm_l, 0, -arm_lz))
        k(ch.sh_r, "rotation_euler", f, (arm_r, 0, -arm_rz))
        k(ch.neck, "rotation_euler", f, (head_rx, 0, 0))


# ---------------------------------------------------------------- sets
def studs_texture(color):
    path = TEX / f"studs_{color.lstrip('#')}.png"
    if not path.exists():
        c = tuple(int(color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        im = Image.new("RGB", (64, 64), c)
        d = ImageDraw.Draw(im)
        dark = tuple(max(0, v - 28) for v in c)
        d.ellipse((18, 18, 46, 46), outline=dark, width=4)
        im.save(path)
    return path


def ground(color, size=80, studs=True):
    bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 0, 0))
    g = bpy.context.object
    if studs:
        g.data.materials.append(img_mat(studs_texture(color), f"studs_{color}"))
        uv = g.data.uv_layers.active.data
        for loop in uv:
            loop.uv = (loop.uv[0] * size / 2, loop.uv[1] * size / 2)
    else:
        g.data.materials.append(mat(color))
    return g


def window_texture(wall, lit=False):
    path = TEX / f"win_{wall.lstrip('#')}_{int(lit)}.png"
    if not path.exists():
        c = tuple(int(wall.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
        im = Image.new("RGB", (128, 128), c)
        d = ImageDraw.Draw(im)
        gl = (255, 225, 120) if lit else (150, 200, 235)
        for x in (16, 72):
            for y in (16, 72):
                d.rectangle((x, y, x + 40, y + 40), fill=gl, outline=(60, 60, 70), width=3)
        im.save(path)
    return path


def building(x, y, w, d, h, wall, lit=False):
    o = box("bld", (w, d, h), (x, y, h / 2), img_mat(window_texture(wall, lit), f"win{wall}{lit}"))
    # tile windows
    uv = o.data.uv_layers.active.data
    for loop in uv:
        loop.uv = (loop.uv[0] * max(1, w / 3), loop.uv[1] * max(1, h / 3))
    return o


def tree(x, y, s=1.0):
    box("trunk", (0.8 * s, 0.8 * s, 3 * s), (x, y, 1.5 * s), "#7a4a24")
    box("leaves", (3.2 * s, 3.2 * s, 2.8 * s), (x, y, 4.2 * s), "#2f9e44", bevel=0.2)


def lamp(x, y, lit=False):
    box("pole", (0.25, 0.25, 6), (x, y, 3), "#4b5563")
    box("lamp", (0.7, 0.7, 0.5), (x, y, 6.1), "#fde68a" if lit else "#d1d5db")


def room(floor, wall, depth=10, width=26, height=12):
    ground(floor, size=60, studs=False)
    box("back", (width, 0.5, height), (0, depth, height / 2), wall)
    box("left", (0.5, depth * 2, height), (-width / 2, 0, height / 2), wall)
    box("right", (0.5, depth * 2, height), (width / 2, 0, height / 2), wall)


def build_set(name):
    """Returns (sky_top, sky_bottom) colours for the background gradient."""
    day = (("#5aa9f0", "#cfeaff"))
    if name == "street":
        ground("#7bbf5a")
        box("road", (60, 8, 0.05), (0, 6, 0.03), "#3f3f46")
        for x in range(-24, 25, 6):
            box("dash", (2.5, 0.25, 0.06), (x, 6, 0.06), "#facc15")
        box("sidewalk", (60, 3, 0.25), (0, 1.5, 0.12), "#d4d4d8")
        for i, (x, col) in enumerate([(-14, "#f87171"), (-6, "#fbbf24"), (3, "#60a5fa"), (12, "#a78bfa")]):
            building(x, 18, 7, 6, 10 + (i % 2) * 6, col)
        lamp(-8, 2.2)
        lamp(8, 2.2)
        tree(-18, 3)
        return day
    if name == "city_night":
        ground("#374151")
        box("road", (60, 8, 0.05), (0, 6, 0.03), "#1f2937")
        for i, (x, col) in enumerate([(-14, "#334155"), (-6, "#475569"), (3, "#1e293b"), (12, "#3f3f46")]):
            building(x, 18, 7, 6, 12 + (i % 2) * 7, col, lit=True)
        lamp(-8, 2.2, True)
        lamp(8, 2.2, True)
        sphere("moon", 1.6, (10, 40, 22), "#fef9c3")
        return ("#0b1026", "#2b3a67")
    if name in ("park", "forest"):
        ground("#4caf50")
        for x, y, s in [(-10, 8, 1.2), (9, 10, 1.0), (-4, 16, 1.3), (14, 18, 1.1), (-16, 14, 0.9)] + (
                [(4, 6, 1.0), (-8, 4, 0.8), (12, 4, 0.9)] if name == "forest" else []):
            tree(x, y, s)
        if name == "park":
            box("bench", (4, 1.2, 0.3), (6, 3, 1.2), "#92400e")
            box("benchback", (4, 0.2, 1), (6, 3.6, 1.8), "#92400e")
            box("path", (3, 40, 0.04), (0, 0, 0.02), "#e7d3a8")
        return day if name == "park" else ("#3f7f6a", "#b5e3c8")
    if name == "beach":
        ground("#f2d68f", studs=False)
        box("sea", (80, 30, 0.1), (0, 25, 0.05), "#38bdf8")
        cyl("umbrella_pole", 0.12, 4, (-6, 4, 2), "#e5e7eb")
        bpy.ops.mesh.primitive_cone_add(radius1=3, depth=1, location=(-6, 4, 4.3))
        bpy.context.object.data.materials.append(mat("#ef4444"))
        return ("#3fa9f5", "#fff1c1")
    if name in ("house", "kitchen", "bedroom"):
        room("#c08457", "#f3e8d0" if name != "bedroom" else "#c7d2fe")
        box("window", (5, 0.1, 3.5), (5, 9.7, 6), img_mat(window_texture("#ffffff"), "winw"))
        if name == "house":
            box("couch", (7, 2.5, 1.6), (-4, 6, 0.8), "#6d28d9", bevel=0.2)
            box("couchback", (7, 0.8, 2.2), (-4, 7.2, 1.9), "#6d28d9", bevel=0.2)
            box("tv", (5, 0.3, 3), (5, 9.4, 3), "#111827")
        elif name == "kitchen":
            box("counter", (14, 2.5, 3), (0, 8.5, 1.5), "#e5e7eb")
            box("fridge", (2.5, 2.5, 6), (9, 8.5, 3), "#d1d5db")
            box("table", (4, 3, 0.3), (-5, 3, 2.4), "#a16207")
        else:
            box("bed", (5, 8, 1.4), (-7, 5, 0.7), "#f472b6", bevel=0.15)
            box("pillow", (4, 1.5, 0.6), (-7, 8.2, 1.6), "#ffffff", bevel=0.2)
            box("wardrobe", (4, 2, 7), (8, 8.5, 3.5), "#92400e")
        return ("#f3e8d0", "#f3e8d0")
    if name in ("school", "classroom"):
        room("#d6b98c", "#bbf7d0")
        box("board", (12, 0.2, 4), (0, 9.6, 6), "#14532d")
        for x in (-6, 0, 6):
            for y in (-1, 4):
                box("desk", (3, 2, 0.25), (x, y, 2.2), "#a16207")
                for dx in (-1.2, 1.2):
                    box("leg", (0.2, 0.2, 2.1), (x + dx, y, 1.05), "#57534e")
        return ("#bbf7d0", "#bbf7d0")
    if name == "office":
        room("#9ca3af", "#e5e7eb")
        box("desk", (6, 3, 0.3), (0, 4, 2.6), "#374151")
        box("monitor", (2.4, 0.2, 1.6), (0, 4.8, 3.7), "#111827")
        return ("#e5e7eb", "#e5e7eb")
    if name == "hospital":
        room("#e5e7eb", "#ffffff")
        box("bed", (4, 8, 1.6), (-6, 5, 0.8), "#bfdbfe", bevel=0.1)
        box("cross", (2.2, 0.1, 0.7), (6, 9.6, 8), "#ef4444")
        box("cross2", (0.7, 0.1, 2.2), (6, 9.6, 8), "#ef4444")
        return ("#ffffff", "#ffffff")
    if name == "shop":
        room("#e7e5e4", "#fde68a")
        box("counter", (10, 2.5, 3), (0, 6, 1.5), "#92400e")
        for x in (-9, 9):
            box("shelf", (4, 1.5, 7), (x, 8.5, 3.5), "#a8a29e")
        return ("#fde68a", "#fde68a")
    if name == "castle":
        ground("#6b8e5a")
        box("wall", (40, 3, 10), (0, 18, 5), "#9ca3af")
        for x in (-16, -6, 6, 16):
            box("tower", (5, 5, 16), (x, 18, 8), "#6b7280")
        return ("#7aa7d8", "#e6eefb")
    if name == "space":
        ground("#9ca3af", studs=False)
        sphere("planet", 6, (-14, 40, 14), "#f97316")
        return ("#020617", "#1e1b4b")
    # baseplate
    ground("#9aa0a6")
    box("spawn", (6, 6, 0.4), (0, 8, 0.2), "#e5e7eb")
    return day


# ---------------------------------------------------------------- props
def prop(p, actors, n):
    t = p.get("type", "")
    count = max(1, min(8, int(p.get("count", 1) or 1)))
    on = p.get("on")
    target = actors.get(on)
    pos = {"left": -4, "center": 0, "right": 4}.get(p.get("pos"), 0)  # 0 = "center" / not given
    label = str(p.get("label", ""))[:28]
    if t in ("label_above", "number_above", "counter") and target:
        path = text_texture(label or "?", TEX / f"lbl_{abs(hash(label))}.png", fg=(255, 255, 120, 255))
        o = plane_with_texture("label", path, 2.8, 1.4, (0, -0.4, 7.0))
        c = o.constraints.new("COPY_LOCATION")  # follows the character but keeps facing the viewer
        c.target = target.root
        c.use_offset = True
        o.location = (0, -0.4, 7.0 * target.scale)
        return [o]
    side = pos if pos else (3.6 if not target or target.root.location.x <= 0 else -3.6)
    tx = target.root.location.x if target else 0.0

    def local(o, parent, loc):  # stick o to a body part, in that part's own space
        o.parent = parent
        o.location = loc
        return o

    if t == "mirror":  # a standing mirror beside the character, with a real reflective glass
        mx = tx + (2.6 if tx <= 0 else -2.6) if target else side
        box("mirror_frame", (2.0, 0.25, 4.2), (mx, 0.6, 2.3), "#5b3a1e", None, 0.05)
        g = box("mirror_glass", (1.7, 0.1, 3.8), (mx, 0.45, 2.35), "#dbeafe")
        try:
            b = g.active_material.node_tree.nodes.get("Principled BSDF")
            b.inputs["Metallic"].default_value = 1.0
            b.inputs["Roughness"].default_value = 0.04
        except Exception:
            pass
        return [g]
    if t == "computer":  # a desk with a glowing laptop, in front of whoever uses it
        cx, cy = (tx, -1.7) if target else (side, 1.2)
        box("desk", (3.4, 1.6, 0.18), (cx, cy, 2.05), "#8b5a2b", None, 0.03)
        for lx in (-1.5, 1.5):
            box("deskleg", (0.18, 1.4, 2.0), (cx + lx, cy, 1.0), "#5c3b1c")
        box("laptop", (1.5, 1.0, 0.08), (cx, cy, 2.18), "#374151")
        scr = box("screen", (1.5, 0.08, 1.0), (cx, cy + 0.5, 2.7), "#93c5fd", rot=(-0.25, 0, 0))
        try:
            b = scr.active_material.node_tree.nodes.get("Principled BSDF")
            b.inputs["Emission Color"].default_value = (0.5, 0.75, 1.0, 1)
            b.inputs["Emission Strength"].default_value = 2.5
        except Exception:
            pass
        return [scr]
    if t in ("book", "flower") and target:  # held in the right hand
        if t == "book":
            o = local(box("book", (0.9, 0.25, 1.2), (0, 0, 0), "#b91c1c", None, 0.02), target.sh_r, (0, -0.55, -1.9))
        else:
            o = local(cyl("stem", 0.05, 1.2, (0, 0, 0), "#15803d"), target.sh_r, (0, -0.55, -1.7))
            local(sphere("bloom", 0.35, (0, 0, 0), "#f472b6"), target.sh_r, (0, -0.55, -1.05))
        return [o]
    if t == "bag" and target:  # backpack on the back
        o = local(box("bag", (1.6, 0.7, 1.7), (0, 0, 0), "#2563eb", None, 0.08), target.torso, (0, 0.85, 1.05))
        local(box("bagpocket", (1.0, 0.25, 0.7), (0, 0, 0), "#1d4ed8", None, 0.05), target.torso, (0, 1.25, 0.8))
        return [o]
    if t == "ball":
        return [sphere("ball", 0.6, (side if not target else tx + 1.8, -0.8, 0.6), "#f97316")]
    if t == "stone" and not target:
        return [sphere("stone", 0.7, (side + (i - (count - 1) / 2) * 1.5, -0.6, 0.5), "#6b7280", scale=(1.2, 1, 0.75))
                for i in range(count)]
    objs = []
    for i in range(count):
        if target:
            par, base = None, (0, 0, 1.0 + i * 0.62)   # built at the origin, then stuck to the head below
        else:
            par, base = None, (pos + (i - (count - 1) / 2) * 1.6, -1.0, 0)
        if t == "brick":
            objs.append(box("brick", (1.1, 0.6, 0.6), (base[0], base[1], base[2] + 0.3 + (0.23 if target else 0)),
                            "#b91c1c", par, 0.03))
        elif t in ("egg", "golden_egg"):
            objs.append(sphere("egg", 0.55, (base[0], base[1], base[2] + 0.7), "#f5c518" if "golden" in t else "#fafafa",
                               par, scale=(1, 1, 1.3)))
        elif t == "coin":
            objs.append(cyl("coin", 0.5, 0.15, (base[0], base[1], base[2] + 0.6), "#f5c518", par, rot=(math.pi / 2, 0, 0)))
        elif t == "heart":
            path = text_texture("♥", TEX / "heart.png", fg=(230, 40, 70, 255), size=(256, 256))
            objs.append(plane_with_texture("heart", path, 1.6, 1.6, (base[0], -0.8, base[2] + 1.2), par))
        elif t == "gift":
            o = box("gift", (1.4, 1.4, 1.4), (base[0], base[1], base[2] + 0.7), "#ef4444", par, 0.03)
            box("ribbon", (0.3, 1.45, 1.45), (base[0], base[1], base[2] + 0.7), "#facc15", par)
            objs.append(o)
        elif t == "sign":
            box("post", (0.3, 0.3, 3), (base[0], base[1] + 2, 1.5), "#78350f")
            path = text_texture(label or "!", TEX / f"sign_{abs(hash(label))}.png", fg=(20, 20, 20, 255),
                                bg=(250, 240, 200, 255), outline=False)
            objs.append(plane_with_texture("sign", path, 4, 2, (base[0], base[1] + 1.8, 3.6), None))
        elif t == "car":
            o = box("car", (6, 2.8, 1.6), (pos, 4, 1.2), "#2563eb", bevel=0.2)
            box("cabin", (3.4, 2.6, 1.3), (pos - 0.3, 4, 2.5), "#93c5fd", bevel=0.2)
            for dx in (-2, 2):
                for dy in (2.6, 5.4):
                    cyl("wheel", 0.6, 0.4, (pos + dx, dy, 0.6), "#111827", rot=(math.pi / 2, 0, 0))
            objs.append(o)
            break
        elif t == "ghost":
            o = sphere("ghost", 1.1, (pos + 3, 2, 3.2), "#f8fafc", scale=(1, 1, 1.3))
            objs.append(o)
        elif t in ("crown",):
            objs.append(cyl("crownp", 0.55, 0.4, (base[0], base[1], base[2] + 0.2), "#f5c518", par, verts=8))
        elif t in ("phone",):
            if target:
                ph = box("phone", (0.5, 0.15, 0.9), (0, -0.6, -1.8), "#111827")
                ph.parent = target.sh_r
                ph.location = (0, -0.6, -1.8)
                return [ph]
        elif t == "clock":
            path = text_texture("12", TEX / "clock.png", fg=(20, 20, 20, 255), bg=(255, 255, 255, 255), size=(256, 256))
            objs.append(plane_with_texture("clock", path, 2, 2, (pos, 9.3, 8), None))
        elif t == "cake":
            o = cyl("cake", 1.2, 1.0, (pos, 0, 2.6), "#fbcfe8")
            box("table", (4, 3, 0.3), (pos, 0, 2.0), "#a16207")
            objs.append(o)
            break
        elif t == "portal":
            bpy.ops.mesh.primitive_torus_add(major_radius=2.2, minor_radius=0.3, location=(pos + 5, 2, 3),
                                             rotation=(math.pi / 2, 0, 0))
            o = bpy.context.object
            o.data.materials.append(mat("#a855f7"))
            objs.append(o)
            break
        elif t == "stone":  # stones piling up on someone
            objs.append(sphere("stone", 0.5, (base[0], base[1], base[2] + 0.45), "#6b7280", par, scale=(1.2, 1, 0.75)))
        elif t == "box":
            objs.append(box("crate", (1.6, 1.6, 1.6), (base[0], base[1], base[2] + 0.8), "#b45309", par, 0.05))
        elif t == "text" and label:
            path = text_texture(label, TEX / f"txt_{abs(hash(label))}.png", fg=(255, 255, 255, 255))
            objs.append(plane_with_texture("txt", path, 6, 3, (pos, 2, 6), None))
            break
    if target:  # attach in the head's own space so the prop follows the character
        for o in objs:
            loc = o.location.copy()
            o.parent = target.neck
            o.location = loc
    # little pop-in animation for props sitting on someone
    for o in objs:
        o.scale = (0.01, 0.01, 0.01)
        o.keyframe_insert("scale", frame=1)
        o.scale = (1, 1, 1)
        o.keyframe_insert("scale", frame=min(n, 8))
    return objs


# ---------------------------------------------------------------- effects
def particles(kind, n):
    rnd = random.Random(7)
    cols = {"confetti": ["#ef4444", "#facc15", "#22c55e", "#3b82f6", "#a855f7"], "rain": ["#93c5fd"],
            "snow": ["#ffffff"], "sparkle": ["#fde047"], "smoke": ["#9ca3af"], "money": ["#22c55e"]}
    count = 160 if kind == "snow" else 70 if kind in ("rain", "confetti") else 30
    for i in range(count):
        c = rnd.choice(cols.get(kind, ["#ffffff"]))
        x, y = rnd.uniform(-12, 12), rnd.uniform(-12, 8) if kind in ("snow", "rain") else rnd.uniform(-3, 6)
        size = ((0.05, 0.05, 0.9) if kind == "rain" else (0.11, 0.11, 0.11) if kind == "snow"
                else (0.3, 0.3, 0.3) if kind != "money" else (0.8, 0.05, 0.4))
        o = box("p", size, (x, y, 14), c)
        speed = rnd.uniform(10, 16) if kind == "rain" else rnd.uniform(2, 4)
        start = rnd.uniform(0, 1.5)
        if kind in ("sparkle", "smoke"):
            z0 = rnd.uniform(1, 6)
            o.location = (x * 0.4, y * 0.3, z0)
            o.scale = (0.01,) * 3
            o.keyframe_insert("scale", frame=1)
            mid = int(rnd.uniform(4, max(5, n - 4)))
            o.scale = (1.5,) * 3 if kind == "smoke" else (1,) * 3
            o.keyframe_insert("scale", frame=mid)
            o.scale = (0.01,) * 3
            o.keyframe_insert("scale", frame=min(n, mid + 10))
            continue
        for f in (1, n):
            tt = (f - 1) / FPS + start
            z = 14 - (tt * speed) % 16
            o.location = (x, y, z)
            o.rotation_euler = (tt * 3, tt * 2, 0) if kind in ("confetti", "money") else (0, 0, 0)
            o.keyframe_insert("location", frame=f)
            o.keyframe_insert("rotation_euler", frame=f)
        for fc in (o.animation_data.action.fcurves if o.animation_data and hasattr(o.animation_data.action, "fcurves") else []):
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"


def face_anim(ch, n, talking, words, seed):
    """Blink every few seconds; flap the mouth on each spoken word when the character is talking."""
    rnd = random.Random(seed)
    blink_at = set()
    t = rnd.uniform(0.4, 1.6)
    while t * FPS < n:
        for k in range(3):
            blink_at.add(int(t * FPS) + 1 + k)
        t += rnd.uniform(2.2, 4.2)
    prev = None
    for f in range(1, n + 1):
        sec = (f - 1) / FPS
        state = ""
        if talking and any(w["start"] - 0.03 <= sec <= w["end"] for w in words):
            state = "talk" if int(sec * 9) % 2 == 0 else ""
        if f in blink_at and state != "talk":
            state = "blink"
        if state != prev or f == 1:
            for v, plane in ch.faces.items():
                plane.hide_render = (v != state)
                plane.keyframe_insert("hide_render", frame=f)
            prev = state


# ---------------------------------------------------------------- camera
def camera(shot, focus_x, n, effect, overlay=False):
    sc = bpy.context.scene
    cd = bpy.data.cameras.new("cam")
    cd.lens = 32
    cam = bpy.data.objects.new("cam", cd)
    sc.collection.objects.link(cam)
    sc.camera = cam
    presets = {  # (distance, height, look_z, lens)
        "wide": (17, 6, 3.0, 26), "medium": (11, 4.2, 3.2, 30), "closeup": (6.0, 4.6, 4.6, 35),
        "low": (10, 1.2, 4.0, 26), "overhead": (9, 20, 1.0, 24), "two_shot": (13, 4.5, 3.2, 28),
    }
    if overlay:  # eye level so the characters sit naturally in an AI-drawn background
        presets = {"wide": (17, 3.4, 3.4, 30), "medium": (12, 3.4, 3.4, 32), "closeup": (8.2, 4.1, 4.0, 36),
                   "low": (11, 1.6, 3.6, 30), "overhead": (12, 3.4, 3.4, 32), "two_shot": (14, 3.4, 3.4, 30)}
    dist, hgt, lz, lens = presets.get(shot, presets["medium"])
    cd.lens = lens
    target = empty("target", (focus_x, 0, lz))
    con = cam.constraints.new("TRACK_TO")
    con.target = target
    con.track_axis = "TRACK_NEGATIVE_Z"
    con.up_axis = "UP_Y"
    push = 1.0 if overlay else (0.88 if effect != "zoom" else 0.6)
    for f, dd in ((1, 1.0), (n, push)):
        cam.location = (focus_x * 0.6, -dist * dd, hgt * (0.95 + 0.05 * dd))
        cam.keyframe_insert("location", frame=f)
    if effect == "shake" and not overlay:
        rnd = random.Random(3)
        for f in range(1, n + 1, 2):
            target.location = (focus_x + rnd.uniform(-0.25, 0.25), rnd.uniform(-0.2, 0.2), lz + rnd.uniform(-0.2, 0.2))
            target.keyframe_insert("location", frame=f)
    return cam


def sky_image(top, bottom, path):
    a = hex2rgb8(top)
    b = hex2rgb8(bottom)
    im = Image.new("RGB", (W, H))
    px = im.load()
    for y in range(H):
        t = y / (H - 1)
        c = tuple(int(a[i] * (1 - t) + b[i] * t) for i in range(3))
        for x in range(W):
            px[x, y] = c
    im.save(path)


def hex2rgb8(h):
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


# ---------------------------------------------------------------- scene
def render_scene(i, scene, chars, duration, out_dir, fast=False, overlay=False, words=(), cinema=False, n_scenes=1,
                 seed=0, frames=None):
    global _MATS, OVERLAY
    OVERLAY = overlay or cinema
    bpy.ops.wm.read_factory_settings(use_empty=True)
    _MATS = {}
    sc = bpy.context.scene
    n = max(12, int(round(duration * FPS)))
    sc.frame_start, sc.frame_end = 1, n
    sc.render.fps = FPS
    sc.render.engine = "BLENDER_WORKBENCH"
    sh = sc.display.shading
    sh.light = "STUDIO"
    sh.color_type = "TEXTURE"
    sh.show_shadows = True
    sh.show_cavity = True
    sh.cavity_type = "WORLD"
    sc.display.light_direction = (0.35, -0.75, 0.6)
    sh.show_specular_highlight = True
    sh.show_object_outline = True
    sh.object_outline_color = (0.04, 0.04, 0.06)
    sh.cavity_ridge_factor, sh.cavity_valley_factor = 1.2, 1.0
    sh.shadow_intensity = 0.5
    try:
        sh.studio_light = "basic.sl"
    except Exception:
        pass
    sc.view_settings.view_transform = "Standard"
    try:
        sc.view_settings.look = "Medium High Contrast"
    except Exception:
        sc.view_settings.look = "None"
    sc.render.film_transparent = True
    scale = 0.5 if fast else 1.0
    sc.render.resolution_x, sc.render.resolution_y = int(W * scale), int(H * scale)
    sc.render.resolution_percentage = 100
    sc.render.image_settings.file_format = "PNG"
    sc.render.image_settings.color_mode = "RGBA"
    if hasattr(sc.display, "render_aa"):
        sc.display.render_aa = "8" if not fast else "FXAA"

    setting = scene.get("setting") if scene.get("setting") in SETTINGS else "street"
    effect = scene.get("effect", "none")
    world_info = None
    if cinema:  # real 3D set, realistic light, directed camera
        import world
        sc.render.engine = "CYCLES"
        cy = sc.cycles
        cy.device = "CPU"
        cy.samples = 10 if fast else int(os.environ.get("STORY_SAMPLES") or "16")
        cy.use_adaptive_sampling = True
        cy.adaptive_threshold = 0.05  # stop early on clean pixels; the denoiser cleans the rest
        for k, v in (("caustics_reflective", False), ("caustics_refractive", False), ("blur_glossy", 1.0),
                     ("transparent_max_bounces", 4), ("use_light_tree", True), ("texture_limit_render", "1024")):
            try:
                setattr(cy, k, v)
            except (AttributeError, TypeError):
                pass
        cy.use_denoising = True
        try:
            cy.denoiser = "OPENIMAGEDENOISE"
        except TypeError:
            pass
        cy.max_bounces, cy.diffuse_bounces, cy.glossy_bounces, cy.transmission_bounces = 4, 2, 2, 2
        sc.render.film_transparent = False
        sc.render.image_settings.file_format = "JPEG"
        sc.render.image_settings.color_mode = "RGB"
        sc.render.image_settings.quality = 93
        sc.view_settings.view_transform = "AgX" if "AgX" in [t.identifier for t in type(sc.view_settings).bl_rna.properties["view_transform"].enum_items] else "Filmic"
        try:
            sc.view_settings.look = "AgX - Medium High Contrast" if sc.view_settings.view_transform == "AgX" else "Medium High Contrast"
        except TypeError:
            pass
        sc.render.resolution_x, sc.render.resolution_y = (360, 640) if fast else (540, 960)
        if os.environ.get("STORY_ASPECT") == "wide":
            sc.render.resolution_x, sc.render.resolution_y = (640, 360) if fast else (854, 480)
        world_info = world.build(setting, night=effect == "night", snow=effect == "snow", rain=effect == "rain",
                                 seed=seed * 31 + i)
        sc.render.use_persistent_data = True
        top, bottom = "#000000", "#000000"
    else:
        top, bottom = ("#000000", "#000000") if overlay else build_set(setting)
    actors = {}
    acts = [a for a in scene.get("actors", []) if a.get("id") in chars][:4]
    # spread people out so arms never overlap: keep the left-to-right order asked for, but space them evenly
    order = {"far_left": 0, "left": 1, "center": 2, "right": 3, "far_right": 4}
    acts = sorted(acts, key=lambda a: (order.get(a.get("pos"), 2), acts.index(a)))
    slots = {1: [0.0], 2: [-2.2, 2.2], 3: [-3.3, 0.0, 3.3], 4: [-4.5, -1.5, 1.5, 4.5]}[max(1, len(acts))]
    GAP = 2.9  # centre-to-centre distance two characters need (body + arms)
    moving = {"walk", "run", "push", "carry"}
    taken = [(slots[j], slots[j]) for j, a in enumerate(acts)  # (lo, hi) x-ranges already used by someone
             if (a.get("action") if a.get("action") in ACTIONS else "idle") not in moving]
    for j, a in enumerate(acts):
        emo = a.get("emotion") if a.get("emotion") in EMOTIONS else "neutral"
        ch = Character(chars[a["id"]], emo)
        x0 = slots[j]
        action = a.get("action") if a.get("action") in ACTIONS else "idle"
        facing = a.get("facing", "camera")
        if facing == "each_other":
            facing_a = math.pi / 2 * (1 if x0 < 0 else -1) * (0.32 if overlay or cinema else 0.6)
        else:
            facing_a = angle_of(facing)
            if (overlay or cinema) and facing in ("left", "right"):
                facing_a = math.copysign(0.6, facing_a)
        x1 = x0
        y0 = y1 = 0.0
        if action in moving:
            # room to walk = up to the next person on each side (never into them), inside the frame
            lo = max([h + GAP for l_, h in taken if h <= x0] + [-4.8])
            hi = min([l_ - GAP for l_, h in taken if l_ >= x0] + [4.8])
            lo, hi = min(lo, x0), max(hi, x0)
            span = min(3.4 if action == "run" else 2.6, hi - lo)
            if span >= 1.2:
                dirn = 1 if (hi - x0) >= (x0 - lo) else -1   # walk towards the side with more room
                x0 = max(lo, min(hi - span, x0 - span / 2)) if dirn > 0 else min(hi, max(lo + span, x0 + span / 2))
                x1 = x0 + dirn * span
            else:  # no room sideways: walk towards the camera instead
                y0, y1 = 1.6, -0.4
            taken.append((min(x0, x1), max(x0, x1)))
        ch.place(x0, y0, facing_a)
        partner_dx = 0.0
        if action == "hug" and len(acts) > 1:
            partner_dx = -x0 * 0.55  # close enough to hug, not inside each other
        animate(ch, action, n, x0, x1, facing_a, partner_dx, y0, y1)
        if action == "sit":  # something to sit on, so nobody hovers in the air
            parts = [((1.9, 1.7, 0.3), (0, 0.25, 0.85), "#6b4f3a"), ((1.9, 0.25, 2.0), (0, 1.05, 1.9), "#6b4f3a")]
            parts += [((0.18, 0.18, 0.75), (lx, ly, 0.37), "#4a3728") for lx in (-0.8, 0.8) for ly in (-0.5, 1.0)]
            for size, loc, col in parts:
                o = box(f"{a['id']}_seat", size, (0, 0, 0), col, None, 0.03)
                o.parent = ch.root  # in the character's own space: moves and turns with them
                o.location = loc
        talking = action == "talk"
        face_anim(ch, n, talking, list(words), i * 31 + j)
        actors[a["id"]] = ch
    for p in scene.get("props", [])[:4]:
        try:
            prop(p, actors, n)
        except Exception as e:
            print("prop failed:", p, e)
    if effect in ("rain", "snow", "confetti", "sparkle", "smoke", "money") and not overlay:
        particles(effect, n)
    if effect == "night" and setting not in ("city_night", "space"):
        top, bottom = "#0b1026", "#2b3a67"
    focus = scene.get("focus")
    shot = scene.get("shot", "medium")
    group_x = [c.root.location.x for c in actors.values()] or [0.0]
    if shot == "closeup" and focus in actors:
        fx = actors[focus].root.location.x
    else:  # keep everyone in frame
        fx = (min(group_x) + max(group_x)) / 2
        spread = max(group_x) - min(group_x)
        if spread > 3 and shot in ("closeup", "medium"):
            shot = "two_shot"
    if cinema:
        import world
        world.direct(scene, actors, n, i, n_scenes, effect, (world_info or {}).get("kind", "outdoor"), seed)
        cam = sc.camera
    else:
        cam = camera(shot, fx, n, effect, overlay)

    d = Path(out_dir) / f"scene_{i:02d}"
    d.mkdir(parents=True, exist_ok=True)
    if not overlay and not cinema:
        sky_image(top, bottom, d / "sky.png")
    elif overlay:  # where each character's feet are on screen, frame by frame (for ground shadows)
        from bpy_extras.object_utils import world_to_camera_view
        import mathutils
        feet = []
        for f in range(1, n + 1):
            sc.frame_set(f)
            row = []
            for ch in actors.values():
                p = ch.root.matrix_world.translation
                a = world_to_camera_view(sc, cam, mathutils.Vector((p.x, p.y, 0.0)))
                b = world_to_camera_view(sc, cam, mathutils.Vector((p.x + 1.3 * ch.root.scale.x, p.y, 0.0)))
                lift = max(0.0, ch.body.location.z)
                row.append([round(a.x, 4), round(1 - a.y, 4), round(abs(b.x - a.x), 4), round(lift, 3)])
            feet.append(row)
        (d / "feet.json").write_text(json.dumps(feet))
    sc.render.filepath = str(d / "frame_")
    if frames:  # only this machine's share of the frames (parallel rendering)
        sc.frame_start, sc.frame_end = frames
    bpy.ops.render.render(animation=True)
    return n


def main():
    story = json.loads(Path(sys.argv[1]).read_text())
    timings = json.loads(Path(sys.argv[2]).read_text())
    out = Path(sys.argv[3])
    fast = "--fast" in sys.argv
    overlay = "--overlay" in sys.argv
    cinema = "--cinema" in sys.argv
    only = None
    for a in sys.argv:
        if a.startswith("--only="):
            only = {int(x) for x in a.split("=")[1].split(",")}
    chars = {c["id"]: c for c in story.get("characters", []) if c.get("id")}
    shard = None
    for a in sys.argv:
        if a.startswith("--shard="):
            k, total = (int(x) for x in a.split("=")[1].split("/"))
            durs = [min(t["duration"], 0.5) if fast else t["duration"] for t in timings["scenes"]]
            counts = [max(12, int(round(d * FPS))) for d in durs]
            allf = [(i, f) for i, c in enumerate(counts) for f in range(1, c + 1)]
            per = -(-len(allf) // total)
            mine = allf[k * per:(k + 1) * per]
            shard = {}
            for i, f in mine:
                lo, hi = shard.get(i, (f, f))
                shard[i] = (min(lo, f), max(hi, f))
            print(f"shard {k}/{total}: {len(mine)} of {len(allf)} frames, scenes {sorted(shard)}", flush=True)
    for i, scene in enumerate(story["scenes"]):
        if only is not None and i not in only:
            continue
        if shard is not None and i not in shard:
            continue
        dur = timings["scenes"][i]["duration"]
        if fast:
            dur = min(dur, 0.5)
        words = timings["scenes"][i].get("words", [])
        n = render_scene(i, scene, chars, dur, out, fast, overlay, words, cinema, len(story["scenes"]),
                         int(hashlib.md5(story.get("rule", "").encode()).hexdigest()[:6], 16) % 1000,
                         shard.get(i) if shard is not None else None)
        print(f"scene {i}: {n} frames", flush=True)


if __name__ == "__main__":
    main()
