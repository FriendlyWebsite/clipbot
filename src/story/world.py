"""Cinematic 3D worlds for story Shorts: textured sets, realistic lighting and a directed camera (Cycles).

Used by animate.py in --cinema mode:
    lights = world.build(setting, night=..., snow=..., rain=..., rnd=...)
    world.direct(scene, actors, n_frames, index, n_scenes, effect)
Characters stand around y=0, x in [-5, 5]; the camera looks from -y towards +y.
"""
import math
import os
import random
from pathlib import Path

import bpy
import mathutils
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

TEX = Path("/tmp/story_tex")
TEX.mkdir(exist_ok=True)
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
KENNEY = [Path(p) for p in (os.environ.get("STORY_ASSETS", ""), "assets/kenney", "/tmp")]


# ------------------------------------------------------------------ textures (made in code, cached)
def _noise(size, scale, seed):
    rnd = np.random.default_rng(seed)
    small = rnd.random((max(2, size // scale), max(2, size // scale))).astype(np.float32)
    im = Image.fromarray((small * 255).astype(np.uint8)).resize((size, size), Image.BICUBIC)
    return np.asarray(im, np.float32) / 255.0


def _save(arr, path):
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(path)
    return path


def tex(kind, color=None, seed=1):
    path = TEX / f"w_{kind}_{color or ''}_{seed}.png".replace("#", "")
    if path.exists():
        return path
    S = 512
    n1, n2 = _noise(S, 64, seed), _noise(S, 8, seed + 1)
    base = np.array(_rgb(color) if color else (128, 128, 128), np.float32)
    img = np.ones((S, S, 3), np.float32) * base
    if kind == "brick":
        rnd = random.Random(seed)
        im = Image.new("RGB", (S, S), _rgb("#c8c2b6"))
        d = ImageDraw.Draw(im)
        bh, bw = S // 16, S // 6
        for r in range(16):
            off = (bw // 2) * (r % 2)
            for c in range(-1, 7):
                j = rnd.uniform(-22, 22)
                col = tuple(int(max(0, min(255, base[i] + j + rnd.uniform(-8, 8)))) for i in range(3))
                d.rectangle((c * bw + off + 3, r * bh + 3, c * bw + off + bw - 3, r * bh + bh - 3), fill=col)
        img = np.asarray(im, np.float32) * (0.82 + 0.3 * n2[..., None])
    elif kind == "planks":
        rnd = random.Random(seed)
        pw = S // 6
        for c in range(6):
            j = rnd.uniform(-18, 18)
            img[:, c * pw:(c + 1) * pw] += j
            img[:, c * pw:c * pw + 3] *= 0.55
        grain = np.sin(np.linspace(0, 90, S))[:, None] * 8 + n2 * 30
        img = img + grain[..., None] * 0.6
        img *= (0.85 + 0.25 * n1[..., None])
    elif kind == "tiles":
        img *= (0.92 + 0.12 * n2[..., None])
        t = S // 4
        for k in range(5):
            img[max(0, k * t - 2):k * t + 2, :] *= 0.65
            img[:, max(0, k * t - 2):k * t + 2] *= 0.65
    elif kind in ("concrete", "asphalt", "stone", "sand", "moon"):
        img *= (0.75 + 0.5 * n1[..., None]) * (0.85 + 0.3 * n2[..., None])
        if kind == "asphalt":
            img *= 0.9 + 0.2 * (np.random.default_rng(seed).random((S, S)) > 0.985)[..., None]
        if kind == "stone":
            for k in range(0, S, S // 4):
                img[k:k + 3, :] *= 0.6
                img[:, (k + (S // 8) * ((k // (S // 4)) % 2)) % S:(k + (S // 8) * ((k // (S // 4)) % 2)) % S + 3] *= 0.6
    elif kind == "grass":
        img *= (0.7 + 0.45 * n2[..., None]) * (0.85 + 0.3 * n1[..., None])
    elif kind == "snow":
        img = np.ones((S, S, 3), np.float32) * np.array((235, 240, 248), np.float32)
        img *= (0.93 + 0.08 * n1[..., None]) * (0.96 + 0.05 * n2[..., None])
    elif kind == "wallpaper":
        img *= (0.95 + 0.08 * n2[..., None])
        for x in range(0, S, S // 8):
            img[:, x:x + S // 32] *= 0.9
    elif kind == "carpet":
        img *= (0.8 + 0.35 * n2[..., None])
    elif kind == "studs":
        im = Image.new("RGB", (64, 64), tuple(int(v) for v in base))
        d = ImageDraw.Draw(im)
        d.ellipse((16, 16, 48, 48), outline=tuple(int(max(0, v - 30)) for v in base), width=4)
        return Path(im.save(path) or path)
    return _save(img, path)


def facade(color, lit, seed):
    path = TEX / f"facade_{color}_{int(lit)}_{seed}.png".replace("#", "")
    if path.exists():
        return path
    rnd = random.Random(seed)
    S = 512
    brick = np.asarray(Image.open(tex("brick", color, seed)).resize((S, S)), np.float32)
    im = Image.fromarray(brick.astype(np.uint8))
    d = ImageDraw.Draw(im)
    for cx in (60, 290):
        for cy in (50, 290):
            on = lit and rnd.random() < 0.7
            glass = (255, 205, 120) if on else (55, 70, 90)
            d.rectangle((cx - 8, cy - 8, cx + 170, cy + 180), fill=(230, 225, 215))
            d.rectangle((cx, cy, cx + 162, cy + 172), fill=glass)
            d.line((cx + 81, cy, cx + 81, cy + 172), fill=(230, 225, 215), width=8)
            d.line((cx, cy + 86, cx + 162, cy + 86), fill=(230, 225, 215), width=8)
    im.save(path)
    return path


def _rgb(h):
    h = str(h).lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4)) if len(h) == 6 else (128, 128, 128)


def _lin(c):
    return tuple((v / 255) ** 2.2 for v in _rgb(c)) + (1,)


# ------------------------------------------------------------------ materials
_M = {}


def pbr(path, scale=0.25, rough=0.7, bump=0.15, emit=0.0, key=None):
    """Image material tiled in world space (box projection) - no UV work needed."""
    k = key or f"{path}{scale}{rough}{emit}"
    if k in _M:
        return _M[k]
    m = bpy.data.materials.new(Path(str(path)).stem)
    m.use_nodes = True
    nt = m.node_tree
    bs = nt.nodes["Principled BSDF"]
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (scale, scale, scale)
    im = nt.nodes.new("ShaderNodeTexImage")
    im.image = bpy.data.images.load(str(path), check_existing=True)
    im.projection = "BOX"
    im.projection_blend = 0.25
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], im.inputs["Vector"])
    nt.links.new(im.outputs["Color"], bs.inputs["Base Color"])
    bs.inputs["Roughness"].default_value = rough
    if bump:
        bp = nt.nodes.new("ShaderNodeBump")
        bp.inputs["Strength"].default_value = bump
        nt.links.new(im.outputs["Color"], bp.inputs["Height"])
        nt.links.new(bp.outputs["Normal"], bs.inputs["Normal"])
    if emit:
        nt.links.new(im.outputs["Color"], bs.inputs["Emission Color"])
        bs.inputs["Emission Strength"].default_value = emit
    m.diffuse_color = (0.5, 0.5, 0.5, 1)
    _M[k] = m
    return m


def solid(color, rough=0.5, emit=0.0, metal=0.0, alpha=1.0):
    k = f"s{color}{rough}{emit}{metal}{alpha}"
    if k in _M:
        return _M[k]
    m = bpy.data.materials.new(f"c{color}")
    m.use_nodes = True
    bs = m.node_tree.nodes["Principled BSDF"]
    bs.inputs["Base Color"].default_value = _lin(color)
    bs.inputs["Roughness"].default_value = rough
    bs.inputs["Metallic"].default_value = metal
    if emit:
        bs.inputs["Emission Color"].default_value = _lin(color)
        bs.inputs["Emission Strength"].default_value = emit
    if alpha < 1:
        bs.inputs["Alpha"].default_value = alpha
    m.diffuse_color = _lin(color)
    _M[k] = m
    return m


# ------------------------------------------------------------------ geometry helpers
def cube(size, loc, material, bevel=0.0, rot=(0, 0, 0), name="b"):
    bpy.ops.mesh.primitive_cube_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.name = name
    o.scale = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if bevel:
        md = o.modifiers.new("bev", "BEVEL")
        md.width = bevel
        md.segments = 2
    o.data.materials.append(material)
    return o


def cyl(r, depth, loc, material, verts=20, rot=(0, 0, 0)):
    bpy.ops.mesh.primitive_cylinder_add(vertices=verts, radius=r, depth=depth, location=loc, rotation=rot)
    o = bpy.context.object
    o.data.materials.append(material)
    return o


def ball(r, loc, material, scale=(1, 1, 1), sub=2):
    bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=sub, radius=r, location=loc)
    o = bpy.context.object
    o.scale = scale
    o.data.materials.append(material)
    bpy.ops.object.shade_smooth()
    return o


def light(kind, loc, energy, color=(1.0, 0.78, 0.55), size=0.3, rot=(0, 0, 0), name="L"):
    ld = bpy.data.lights.new(name, kind)
    ld.energy = energy
    ld.color = color
    if kind in ("POINT", "SPOT"):
        ld.shadow_soft_size = size
    if kind == "AREA":
        ld.size = size
    o = bpy.data.objects.new(name, ld)
    bpy.context.scene.collection.objects.link(o)
    o.location = loc
    o.rotation_euler = rot
    return o


def label(text, loc, w=1.6, h=0.7, rot=(math.pi / 2, 0, 0), fg=(30, 30, 30), bg=(235, 230, 210)):
    path = TEX / f"lbl_{abs(hash(text + str(fg) + str(bg)))}.png"
    if not path.exists():
        im = Image.new("RGB", (256, 112), bg)
        d = ImageDraw.Draw(im)
        f = ImageFont.truetype(FONT, 64)
        bb = d.textbbox((0, 0), text, font=f)
        d.text(((256 - bb[2] + bb[0]) / 2, (112 - bb[3] + bb[1]) / 2 - bb[1]), text, font=f, fill=fg)
        im.save(path)
    bpy.ops.mesh.primitive_plane_add(size=1, location=loc, rotation=rot)
    o = bpy.context.object
    o.scale = (w, h, 1)
    m = bpy.data.materials.new("lbl")
    m.use_nodes = True
    t = m.node_tree.nodes.new("ShaderNodeTexImage")
    t.image = bpy.data.images.load(str(path))
    m.node_tree.links.new(t.outputs["Color"], m.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
    o.data.materials.append(m)
    return o


def kenney(name, loc, scale, rot_z=0.0):
    """Place a free Kenney model (CC0/MIT) if it is available; returns None otherwise."""
    for base in KENNEY:
        for kit in ("Starter-Kit-City-Builder", "Starter-Kit-Racing", "Starter-Kit-3D-Platformer"):
            for p in (base / f"kn_{kit}" / "models" / f"{name}.glb", base / kit / "models" / f"{name}.glb"):
                if p.exists():
                    before = set(bpy.context.scene.objects)
                    bpy.ops.import_scene.gltf(filepath=str(p))
                    new = [o for o in bpy.context.scene.objects if o not in before]
                    root = bpy.data.objects.new(f"k_{name}", None)
                    bpy.context.scene.collection.objects.link(root)
                    for o in new:
                        if o.parent is None:
                            o.parent = root
                    root.location = loc
                    root.scale = (scale,) * 3
                    root.rotation_euler = (0, 0, rot_z)
                    return root
    return None


def tree(x, y, s, rnd, snow=False):
    cyl(0.35 * s, 3.2 * s, (x, y, 1.6 * s), solid("#6b4423", 0.9), verts=10)
    leaf = solid("#e9eef5" if snow else rnd.choice(["#2f7d32", "#3c8d3f", "#357a38"]), 0.8)
    for k in range(3):
        ball((1.6 - k * 0.35) * s, (x + rnd.uniform(-0.3, 0.3) * s, y + rnd.uniform(-0.3, 0.3) * s, (3.6 + k * 1.0) * s),
             leaf, scale=(1, 1, 0.85), sub=1)


def lamp_post(x, y, night, lights):
    cyl(0.12, 6.5, (x, y, 3.25), solid("#2b2f36", 0.5, metal=0.6), verts=10)
    cube((1.2, 0.18, 0.18), (x + 0.5, y, 6.4), solid("#2b2f36", 0.5, metal=0.6))
    cube((0.45, 0.45, 0.3), (x + 1.0, y, 6.25), solid("#fff2c8", 0.3, emit=6.0 if night else 0.3))
    if night:
        lights.append(light("POINT", (x + 1.0, y, 5.9), 650, size=0.4))


# ------------------------------------------------------------------ sky and lighting
def sky(kind):
    sc = bpy.context.scene
    w = bpy.data.worlds.new("w")
    sc.world = w
    w.use_nodes = True
    nt = w.node_tree
    bg = nt.nodes["Background"]
    if kind in ("day", "golden"):
        sk = nt.nodes.new("ShaderNodeTexSky")
        for t in ("MULTIPLE_SCATTERING", "NISHITA", "SINGLE_SCATTERING", "HOSEK_WILKIE"):
            try:
                sk.sky_type = t
                break
            except TypeError:
                continue
        try:
            sk.sun_elevation = math.radians(38 if kind == "day" else 9)
            sk.sun_rotation = math.radians(140)
        except AttributeError:
            pass
        nt.links.new(sk.outputs["Color"], bg.inputs["Color"])
        bg.inputs["Strength"].default_value = 0.35 if kind == "day" else 0.3
        sun = light("SUN", (0, 0, 30), 3.2 if kind == "day" else 2.2,
                    color=(1, 0.96, 0.9) if kind == "day" else (1, 0.72, 0.45),
                    rot=(math.radians(50 if kind == "day" else 78), 0, math.radians(35)))
        sun.data.angle = math.radians(2.5)
    elif kind == "night":
        bg.inputs["Color"].default_value = (0.018, 0.028, 0.07, 1)
        bg.inputs["Strength"].default_value = 1.0
        moon = light("SUN", (0, 0, 30), 0.75, color=(0.6, 0.7, 1.0), rot=(math.radians(55), 0, math.radians(-30)))
        moon.data.angle = math.radians(1)
    elif kind == "space":
        bg.inputs["Color"].default_value = (0.002, 0.002, 0.008, 1)
        light("SUN", (0, 0, 30), 2.0, color=(1, 0.95, 0.9), rot=(math.radians(60), 0, math.radians(40)))
    else:  # interior: soft fill from the world
        bg.inputs["Color"].default_value = (0.55, 0.52, 0.48, 1)
        bg.inputs["Strength"].default_value = 0.25


# ------------------------------------------------------------------ sets
def merge_static(before):
    """Joins every mesh the set added into one object (modifiers applied): far fewer objects to sync per frame."""
    meshes = [o for o in bpy.context.scene.objects if o.type == "MESH" and o not in before]
    if len(meshes) < 2:
        return
    bpy.ops.object.select_all(action="DESELECT")
    for o in meshes:
        o.select_set(True)
    bpy.context.view_layer.objects.active = meshes[0]
    bpy.ops.object.convert(target="MESH")
    bpy.ops.object.join()
    bpy.ops.object.select_all(action="DESELECT")


def build(setting, night=False, snow=False, rain=False, seed=1):
    _M.clear()  # each scene starts from a fresh Blender file, so old materials are gone
    before = set(bpy.context.scene.objects)
    info = _build(setting, night, snow, rain, seed)
    try:
        merge_static(before)
    except Exception as e:
        print("merge skipped:", e)
    return info


def _build(setting, night=False, snow=False, rain=False, seed=1):
    """Builds the set and its lighting. Returns a dict with 'kind' (outdoor/indoor) and 'depth' (corridor)."""
    rnd = random.Random(seed)
    lights = []
    outdoor = setting in ("street", "city_night", "park", "forest", "beach", "castle", "space", "baseplate")
    if setting == "city_night":
        night = True
    if outdoor:
        sky("space" if setting == "space" else "night" if night else "golden" if rnd.random() < 0.25 else "day")
    else:
        sky("interior")
    bpy.context.scene.view_settings.exposure = -1.1 if (snow and outdoor and not night) else -0.4 if outdoor and not night else 0.25 if night else 0.0
    ground_snow = snow and outdoor
    if setting in ("street", "city_night"):
        _street(night, ground_snow, rnd, lights)
    elif setting in ("park", "forest"):
        _park(night, ground_snow, rnd, lights, forest=setting == "forest")
    elif setting in ("school",):
        _hallway(rnd, lights)
        return {"kind": "corridor"}
    elif setting == "classroom":
        _classroom(rnd, lights)
    elif setting in ("house", "kitchen", "bedroom"):
        _home(setting, night, rnd, lights)
    elif setting == "shop":
        _shop(rnd, lights)
    elif setting == "hospital":
        _hospital(rnd, lights)
    elif setting == "office":
        _office(rnd, lights)
    elif setting == "beach":
        _beach(rnd, lights)
    elif setting == "castle":
        _castle(night, ground_snow, rnd, lights)
    elif setting == "space":
        _space(rnd, lights)
    else:
        _baseplate(rnd, lights)
    return {"kind": "outdoor" if outdoor else "indoor"}


def _ground(material, size=140):
    bpy.ops.mesh.primitive_plane_add(size=size, location=(0, 20, 0))
    g = bpy.context.object
    g.data.materials.append(material)
    return g


def _street(night, snow, rnd, lights):
    walk = pbr(tex("snow", seed=3) if snow else tex("tiles", "#a9a59c", 2), 0.35, 0.8 if snow else 0.7)
    road = pbr(tex("snow", seed=4) if snow else tex("asphalt", "#3a3b3f", 5), 0.12, 0.85 if snow else 0.6)
    _ground(walk)
    cube((140, 9, 0.05), (0, 9.5, 0.02), road, name="road")
    if not snow:
        for x in range(-40, 41, 7):
            cube((3, 0.25, 0.01), (x, 9.5, 0.05), solid("#e8d27a", 0.5))
    cube((140, 0.4, 0.22), (0, 5.0, 0.11), pbr(tex("concrete", "#9c9a94", 6), 0.3), name="curb")
    colors = ["#8c4a3a", "#7d5a46", "#5d4a3e", "#6e3b35", "#7a6a55", "#4f5560"]
    x = -34.0
    while x < 34:
        w = rnd.uniform(8, 12)
        h = rnd.uniform(11, 20)
        col = rnd.choice(colors)
        b = cube((w - 0.4, 8, h), (x + w / 2, 19, h / 2), pbr(facade(col, night, rnd.randint(1, 999)), 0.16, 0.8,
                                                              emit=1.4 if night else 0.0))
        cube((w - 0.2, 8.4, 0.5), (x + w / 2, 19, h + 0.25), solid("#3d3a37", 0.7))
        if rnd.random() < 0.5:  # shop door with a little sign and a warm light
            cube((1.8, 0.2, 3.0), (x + w / 2, 14.95, 1.5), solid("#4a2f22", 0.6))
            if night:
                lights.append(light("POINT", (x + w / 2, 14.2, 3.4), 120, size=0.5))
        if snow:
            cube((w - 0.2, 8.6, 0.35), (x + w / 2, 19, h + 0.6), solid("#eef2f8", 0.9))
        x += w
    for lx in (-11, 9):
        lamp_post(lx, 4.2, night, lights)
    car = kenney("vehicle-truck-red", (6.5, 8.0, 0.0), 2.3, math.pi / 2) or None
    if car is None:
        cube((5.5, 2.6, 1.5), (6.5, 8, 1.0), solid("#2f5fb8", 0.35), bevel=0.25)
        cube((3, 2.4, 1.2), (6.2, 8, 2.3), solid("#9cc3e6", 0.1), bevel=0.2)
    for tx in (-18, 17):
        tree(tx, 3.5, 0.9, rnd, snow)
    if night:  # a couple of warm windows lighting the street
        lights.append(light("AREA", (-4, 13, 7), 350, size=6, rot=(math.radians(-80), 0, 0)))


def _park(night, snow, rnd, lights, forest=False):
    _ground(pbr(tex("snow", seed=7) if snow else tex("grass", "#4f8a3a", 8), 0.2, 0.9))
    cube((3.2, 80, 0.04), (0, 20, 0.02), pbr(tex("snow", seed=9) if snow else tex("sand", "#c9b48a", 9), 0.3, 0.9))
    spots = [(-9, 9), (8, 11), (-4, 19), (13, 20), (-15, 15), (4, 28), (-11, 30), (17, 6)]
    if forest:
        spots += [(-6, 5), (6, 6), (-18, 7), (19, 14), (0, 36), (9, 33)]
    for x, y in spots:
        tree(x, y, rnd.uniform(0.85, 1.3), rnd, snow)
    if not forest:
        cube((4, 1.2, 0.3), (5.5, 3.2, 1.2), pbr(tex("planks", "#8b5a2b", 10), 0.5))
        cube((4, 0.2, 1.0), (5.5, 3.75, 1.9), pbr(tex("planks", "#8b5a2b", 10), 0.5))
        for dx in (-1.7, 1.7):
            cube((0.2, 1.2, 1.1), (5.5 + dx, 3.2, 0.55), solid("#2b2f36", 0.5, metal=0.6))
        if not kenney("pavement-fountain", (-6, 12, 0), 7.0):
            cyl(2.2, 1.0, (-6, 12, 0.5), pbr(tex("stone", "#9a978f", 11), 0.4))
        lamp_post(-3.5, 5, night, lights)
        lamp_post(10, 14, night, lights)


def _room(floor, wall, width=24, depth=11, height=10, window=True, ceiling_light=True, lights=None):
    _ground(floor, 80)
    cube((width, 0.4, height), (0, depth, height / 2), wall, name="back")
    cube((0.4, depth + 30, height), (-width / 2, depth - 15, height / 2), wall, name="wl")
    cube((0.4, depth + 30, height), (width / 2, depth - 15, height / 2), wall, name="wr")
    cube((width, depth + 30, 0.3), (0, depth - 15, height), solid("#efece6", 0.8), name="ceil")
    cube((width, 0.25, 0.6), (0, depth - 0.25, 0.3), solid("#efe9dd", 0.5))  # skirting board
    if window:
        cube((5, 0.3, 3.6), (5.5, depth - 0.1, 5.6), solid("#bcd7f2", 0.05, emit=2.2))
        cube((5.4, 0.35, 0.25), (5.5, depth - 0.15, 3.7), solid("#f4f1ea", 0.5))
        lights.append(light("AREA", (5.5, depth - 1.0, 5.6), 400, color=(0.85, 0.9, 1.0), size=4,
                            rot=(math.radians(90), 0, 0)))
    if ceiling_light:
        lights.append(light("AREA", (0, depth / 2 - 4, height - 0.4), 900, color=(1.0, 0.9, 0.78), size=6))
        lights.append(light("POINT", (0, -6, height - 1), 250, size=1.5))


def _home(setting, night, rnd, lights):
    wall = pbr(tex("wallpaper", rnd.choice(["#d9c7a7", "#c7d2c0", "#cfc0d8", "#e2d3b8"]), 12), 0.12, 0.85, bump=0.05)
    _room(pbr(tex("planks", "#9b6b40", 13), 0.22, 0.45), wall, window=True, lights=lights)
    cube((7, 5, 0.03), (-1, 4, 0.02), pbr(tex("carpet", "#7a3b3b", 14), 0.3, 0.95))
    if setting == "house":
        cube((7, 2.6, 1.4), (-5, 8.6, 0.9), solid("#5b4a8a", 0.8), bevel=0.25)
        cube((7, 0.9, 2.4), (-5, 9.6, 1.9), solid("#5b4a8a", 0.8), bevel=0.25)
        cube((4.6, 0.25, 2.7), (5.5, 10.6, 2.8), solid("#141518", 0.2))
        cube((5.5, 1.4, 1.6), (5.5, 10, 0.8), pbr(tex("planks", "#6b4a2b", 15), 0.4))
        lights.append(light("POINT", (-9.5, 8.5, 4.2), 180, size=0.6))
        cyl(0.6, 1.0, (-9.5, 8.5, 4.6), solid("#f3e3c0", 0.6, emit=2.0))
        cyl(0.08, 4.2, (-9.5, 8.5, 2.1), solid("#2b2f36", 0.4, metal=0.6))
    elif setting == "kitchen":
        cube((14, 2.4, 3.2), (-1, 9.6, 1.6), solid("#f0ede6", 0.4))
        cube((14.2, 2.6, 0.25), (-1, 9.5, 3.3), pbr(tex("stone", "#55524e", 16), 0.4, 0.3))
        cube((2.8, 2.6, 6.5), (8.6, 9.5, 3.25), solid("#d4d8dc", 0.25, metal=0.4), bevel=0.1)
        cube((5, 3.2, 0.25), (-5, 3, 2.7), pbr(tex("planks", "#8b5a2b", 17), 0.4))
        for dx in (-2.2, 2.2):
            for dy in (-1.3, 1.3):
                cube((0.25, 0.25, 2.6), (-5 + dx, 3 + dy, 1.3), solid("#5c3d22", 0.6))
    else:
        cube((5.5, 8.5, 1.5), (-7, 6.5, 0.75), solid("#e8e2f0", 0.9), bevel=0.2)
        cube((5.5, 6.5, 0.6), (-7, 6.0, 1.7), solid("#6f8fd6", 0.9), bevel=0.25)
        cube((4.2, 1.4, 0.8), (-7, 9.8, 1.9), solid("#ffffff", 0.9), bevel=0.3)
        cube((4, 2.2, 7.5), (8.8, 9.6, 3.75), pbr(tex("planks", "#7a5232", 18), 0.4))
        for k, c in enumerate(["#e85d5d", "#5d9be8", "#e8c95d"]):
            cube((1.8, 0.05, 2.4), (-2 + k * 2.6, 10.75, 6.5), solid(c, 0.6))
    if night:
        lights.append(light("POINT", (0, 2, 7), 150, size=1.0))


def _hallway(rnd, lights):
    floor = pbr(tex("tiles", "#c9c4b8", 20), 0.25, 0.25)
    _ground(floor, 160)
    L, W, H = 70, 11, 9
    wall = pbr(tex("wallpaper", "#d8d4c6", 21), 0.12, 0.8, bump=0.03)
    for sx in (-1, 1):
        cube((0.4, L, H), (sx * W / 2, L / 2 - 8, H / 2), wall)
        x = sx * (W / 2 - 0.55)
        y = -6.0
        colors = ["#2f6db5", "#c23b3b", "#2f9e6b", "#d98a2b"]
        while y < L - 12:
            if rnd.random() < 0.18:  # classroom door with a number
                cube((0.25, 2.4, 6.0), (sx * (W / 2 - 0.15), y + 1.2, 3.0), pbr(tex("planks", "#7a4e2d", 22), 0.4))
                label(str(rnd.randint(10, 39)), (sx * (W / 2 - 0.3), y + 1.2, 6.6), 0.9, 0.5,
                      rot=(math.pi / 2, 0, -sx * math.pi / 2))
                y += 3.2
                continue
            col = rnd.choice(colors)
            cube((1.0, 1.15, 6.2), (x, y + 0.6, 3.1), solid(col, 0.35, metal=0.3))
            for vz in (4.9, 5.1, 5.3):
                cube((0.05, 0.6, 0.06), (x - sx * 0.52, y + 0.6, vz), solid("#1d1f24", 0.5))
            y += 1.2
    cube((W, L, 0.3), (0, L / 2 - 8, H), solid("#eceae4", 0.8))
    cube((W, 0.4, H), (0, L - 8, H / 2), wall)
    for y in range(-4, L - 10, 7):  # ceiling light panels down the corridor
        cube((2.4, 1.2, 0.08), (0, y, H - 0.2), solid("#ffffff", 0.3, emit=5.0))
        lights.append(light("AREA", (0, y, H - 0.35), 380, color=(1.0, 0.96, 0.9), size=2.2))


def _classroom(rnd, lights):
    _room(pbr(tex("planks", "#a8794a", 23), 0.22, 0.5), pbr(tex("wallpaper", "#cfe0c8", 24), 0.12, 0.85, bump=0.03),
          lights=lights)
    cube((12, 0.2, 4), (-2, 10.75, 5.5), solid("#24452e", 0.9))
    cube((12.4, 0.3, 0.3), (-2, 10.7, 3.4), pbr(tex("planks", "#7a5232", 25), 0.4))
    for x in (-7, 0, 7):
        for y in (-2, 4):
            cube((3, 2, 0.2), (x, y, 2.3), pbr(tex("planks", "#b88a5a", 26), 0.4))
            for dx in (-1.3, 1.3):
                cube((0.15, 0.15, 2.2), (x + dx, y, 1.1), solid("#5a5e66", 0.4, metal=0.6))


def _shop(rnd, lights):
    _room(pbr(tex("tiles", "#d9d4c8", 27), 0.3, 0.3), pbr(tex("wallpaper", "#e8d8a8", 28), 0.12, 0.8, bump=0.03),
          window=False, lights=lights)
    cube((9, 2.4, 3.0), (2, 6.5, 1.5), pbr(tex("planks", "#7a4e2d", 29), 0.4))
    for x in (-9, 9):
        for z in (1.2, 3.0, 4.8, 6.6):
            cube((4, 1.6, 0.15), (x, 9.6, z), solid("#9a9690", 0.5))
            for k in range(5):
                cube((0.6, 0.9, 1.1), (x - 1.6 + k * 0.8, 9.6, z + 0.62),
                     solid(rnd.choice(["#e35d5d", "#5db1e3", "#e3c95d", "#6fd18a", "#d46fd1"]), 0.5))


def _hospital(rnd, lights):
    _room(pbr(tex("tiles", "#e6e8ea", 30), 0.3, 0.2), pbr(tex("wallpaper", "#e9f0f2", 31), 0.12, 0.8, bump=0.02),
          lights=lights)
    cube((4.4, 8.4, 1.6), (-6.5, 6.5, 1.0), solid("#f5f7fa", 0.6), bevel=0.15)
    cube((4.2, 6.0, 0.5), (-6.5, 6.0, 2.0), solid("#a9c8e8", 0.8), bevel=0.2)
    cube((1.6, 0.6, 1.2), (-2.5, 9.6, 4.5), solid("#202428", 0.3))
    cube((1.3, 0.05, 0.9), (-2.5, 9.28, 4.5), solid("#3be37a", 0.3, emit=2.5))
    cube((0.12, 9, 7), (-3.6, 6, 3.5), solid("#b8d8d0", 0.9))


def _office(rnd, lights):
    _room(pbr(tex("carpet", "#5a6270", 32), 0.3, 0.9), pbr(tex("wallpaper", "#e4e4e0", 33), 0.12, 0.8, bump=0.02),
          lights=lights)
    for x in (-6, 6):
        cube((5, 2.6, 0.2), (x, 5, 2.6), solid("#e9e6df", 0.4))
        cube((2.0, 0.15, 1.3), (x, 5.8, 3.5), solid("#15171a", 0.25))
        cube((1.8, 0.05, 1.1), (x, 5.71, 3.5), solid("#6aa3ff", 0.3, emit=1.8))
        for dx in (-2.3, 2.3):
            cube((0.15, 2.4, 2.5), (x + dx, 5, 1.25), solid("#7a7e86", 0.4, metal=0.5))


def _beach(rnd, lights):
    _ground(pbr(tex("sand", "#dcc38f", 34), 0.25, 0.95))
    bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 120, 0.05))
    bpy.context.object.data.materials.append(solid("#2a7fb8", 0.05))
    cyl(0.12, 5, (-6, 5, 2.5), solid("#f0f0f0", 0.5))
    bpy.ops.mesh.primitive_cone_add(vertices=16, radius1=3.4, depth=1.1, location=(-6, 5, 5.0))
    bpy.context.object.data.materials.append(solid("#e64a4a", 0.6))
    cube((3.4, 1.6, 0.1), (-3, 3, 0.1), solid("#f2d14a", 0.9))
    tree(14, 18, 1.2, rnd)


def _castle(night, snow, rnd, lights):
    _ground(pbr(tex("snow", seed=35) if snow else tex("grass", "#5f8a45", 35), 0.2, 0.9))
    stone = pbr(tex("stone", "#8d8a83", 36), 0.25, 0.8)
    cube((50, 3, 11), (0, 22, 5.5), stone)
    for x in (-18, -6, 6, 18):
        cyl(3, 19, (x, 22, 9.5), stone, verts=16)
        bpy.ops.mesh.primitive_cone_add(vertices=16, radius1=3.6, depth=4, location=(x, 22, 21))
        bpy.context.object.data.materials.append(solid("#7a2f2f", 0.7))
    cube((6, 1, 8), (0, 20.4, 4), pbr(tex("planks", "#5a3b22", 37), 0.4))
    if night:
        for x in (-3, 3):
            lights.append(light("POINT", (x, 19.5, 6), 300, size=0.3))
            ball(0.3, (x, 19.8, 6), solid("#ffb347", 0.3, emit=8))


def _space(rnd, lights):
    _ground(pbr(tex("moon", "#9a9a9e", 38), 0.15, 0.9))
    ball(9, (-22, 70, 22), solid("#e07b39", 0.7), sub=3)
    for _ in range(140):
        ball(0.06, (rnd.uniform(-70, 70), rnd.uniform(60, 90), rnd.uniform(5, 60)), solid("#ffffff", 0.5, emit=12), sub=1)


def _baseplate(rnd, lights):
    m = bpy.data.materials.new("studs")
    m.use_nodes = True
    nt = m.node_tree
    t = nt.nodes.new("ShaderNodeTexImage")
    t.image = bpy.data.images.load(str(tex("studs", "#7fa65a", 39)))
    t.interpolation = "Closest"
    tc = nt.nodes.new("ShaderNodeTexCoord")
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (0.5, 0.5, 0.5)
    nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
    nt.links.new(mp.outputs["Vector"], t.inputs["Vector"])
    nt.links.new(t.outputs["Color"], nt.nodes["Principled BSDF"].inputs["Base Color"])
    _ground(m)
    for k in range(10):
        cube((rnd.uniform(2, 5), rnd.uniform(2, 5), rnd.uniform(1, 6)),
             (rnd.uniform(-25, 25), rnd.uniform(15, 40), 1.5),
             solid(rnd.choice(["#d94141", "#4171d9", "#e8c341", "#41b85a"]), 0.4))


# ------------------------------------------------------------------ the director
def _cam(name, lens, loc, target, roll=0.0, dof=None):
    cd = bpy.data.cameras.new(name)
    cd.lens = lens
    cd.clip_end = 400
    if os.environ.get("STORY_ASPECT") == "wide":  # 16:9 long videos: same height of view, wider sides
        cd.sensor_fit = "VERTICAL"
        cd.sensor_height = 26  # a little tighter than the tall framing so characters stay big
    cam = bpy.data.objects.new(name, cd)
    bpy.context.scene.collection.objects.link(cam)
    cam.location = loc
    tgt = bpy.data.objects.new(name + "_t", None)
    bpy.context.scene.collection.objects.link(tgt)
    tgt.location = target
    c = cam.constraints.new("TRACK_TO")
    c.target = tgt
    c.track_axis = "TRACK_NEGATIVE_Z"
    c.up_axis = "UP_Y"
    if dof is not None:
        cd.dof.use_dof = True
        cd.dof.focus_object = dof
        cd.dof.aperture_fstop = 2.4
    return cam, tgt


def _move(obj, f0, f1, a, b):
    obj.location = a
    obj.keyframe_insert("location", frame=f0)
    obj.location = b
    obj.keyframe_insert("location", frame=f1)


def _handheld(tgt, f0, f1, amp, seed):
    rnd = random.Random(seed)
    base = tgt.location.copy()
    for f in range(f0, f1 + 1, 3):
        tgt.location = base + mathutils.Vector((rnd.uniform(-amp, amp), 0, rnd.uniform(-amp, amp) * 0.7))
        tgt.keyframe_insert("location", frame=f)


def direct(scene, actors, n, index, n_scenes, effect, kind="outdoor", seed=0):
    """Plans 1-3 shots for the scene and binds cameras to timeline markers (hard cuts)."""
    rnd = random.Random(seed * 97 + index)
    sc = bpy.context.scene
    acts = list(actors.values())
    xs = [a.root.location.x for a in acts] or [0.0]
    gx = (min(xs) + max(xs)) / 2
    spread = max(xs) - min(xs)
    focus = actors.get(scene.get("focus")) or (acts[0] if acts else None)
    fx = focus.root.location.x if focus else gx
    head_z = 5.4 * (focus.scale if focus else 1.0)
    twist = index == n_scenes - 2
    last = index == n_scenes - 1
    first = index == 0
    emo = {a.get("emotion") for a in scene.get("actors", [])}
    action = {a.get("action") for a in scene.get("actors", [])}
    sec = n / 24
    k = 1 if sec < 2.6 else 2 if sec < 5.2 else 3
    if first:
        plan = ["establish", "medium"][:k]
    elif last:
        plan = (["medium", "crane"] if k > 1 else ["crane"])
    elif twist:
        plan = (["punch", "face"] if k > 1 else ["punch"])
    else:
        pool = ["medium", "face", "low", "two", "side", "overhead" if action & {"fall", "sleep", "lie_down"} else "face"]
        if len(acts) < 2:
            pool.remove("two")
        if kind == "corridor":
            pool += ["corridor", "corridor"]
        if emo & {"shocked", "scared", "crying", "sad", "angry", "worried"}:
            pool += ["face", "face"]
        rnd.shuffle(pool)
        plan = [pool[0]]
        for p in pool[1:]:
            if len(plan) >= k:
                break
            if p != plan[-1]:
                plan.append(p)
    cuts = [round(n * j / len(plan)) + 1 for j in range(len(plan) + 1)]
    focus_empty = bpy.data.objects.new("focus", None)
    sc.collection.objects.link(focus_empty)
    if focus:
        focus_empty.parent = focus.neck
        focus_empty.location = (0, -0.3, 0.6)
    cams = []
    for j, shot in enumerate(plan):
        f0, f1 = cuts[j], max(cuts[j] + 1, cuts[j + 1] - 1)
        side = rnd.choice((-1, 1))
        sc.frame_set((f0 + f1) // 2)  # aim at where everyone is during this shot, not where they end up
        xs = [a.root.matrix_world.translation.x for a in acts] or [0.0]
        gx = (min(xs) + max(xs)) / 2
        spread = max(xs) - min(xs)
        fx = focus.root.matrix_world.translation.x if focus else gx
        if shot == "establish":
            cam, t = _cam("c", 24, (gx + 4 * side, -22, 7.5), (gx, 2, 3.4))
            _move(cam, f0, f1, (gx + 4 * side, -22, 7.5), (gx + 2 * side, -16, 6.0))
        elif shot == "medium":
            w = 11 + spread * 0.8
            cam, t = _cam("c", 32, (gx - 1.2 * side, -w, 4.4), (gx, 0, 3.6))
            _move(cam, f0, f1, (gx - 1.2 * side, -w, 4.4), (gx + 1.2 * side, -w + 1.2, 4.2))
        elif shot == "face":
            cam, t = _cam("c", 50, (fx + 1.4 * side, -10.5, head_z + 0.1), (fx, 0, head_z - 0.6), dof=focus_empty)
            _move(cam, f0, f1, (fx + 1.4 * side, -10.5, head_z + 0.1), (fx + 1.0 * side, -9.4, head_z))
            _handheld(t, f0, f1, 0.06, index * 7 + j)
        elif shot == "low":
            cam, t = _cam("c", 22, (fx + 2.0 * side, -7.5, 1.0), (fx, 0, 4.6))
            _move(cam, f0, f1, (fx + 2.0 * side, -7.5, 1.0), (fx + 1.4 * side, -6.3, 1.1))
        elif shot == "two":
            a, b = sorted(acts, key=lambda c: c.root.location.x)[:2]
            mx = (a.root.location.x + b.root.location.x) / 2
            cam, t = _cam("c", 30, (mx + 7 * side, -10, 4.6), (mx, 0, 3.8))
            _move(cam, f0, f1, (mx + 7 * side, -10, 4.6), (mx + 4.5 * side, -11.5, 4.4))
        elif shot == "side":
            cam, t = _cam("c", 35, (fx + 12 * side, -4, 4.0), (fx, 0, 3.6))
            _move(cam, f0, f1, (fx + 12 * side, -4, 4.0), (fx + 11 * side, -6, 4.0))
        elif shot == "overhead":
            cam, t = _cam("c", 28, (gx, -5, 17), (gx, 0.5, 0.5))
            _move(cam, f0, f1, (gx, -5, 17), (gx, -4, 13))
        elif shot == "corridor":
            cam, t = _cam("c", 26, (gx + 0.8 * side, -20, 4.6), (gx, 10, 3.8))
            _move(cam, f0, f1, (gx + 0.8 * side, -20, 4.6), (gx + 0.4 * side, -12, 4.4))
        elif shot == "punch":
            cam, t = _cam("c", 40, (fx, -14, head_z), (fx, 0, head_z - 0.3), dof=focus_empty)
            cam.location = (fx, -14, head_z)
            cam.keyframe_insert("location", frame=f0)
            cam.location = (fx, -9.0, head_z)
            cam.keyframe_insert("location", frame=min(f1, f0 + 6))
            cam.location = (fx, -8.6, head_z)
            cam.keyframe_insert("location", frame=f1)
            _handheld(t, f0, min(f1, f0 + 14), 0.18, index)
        else:  # crane: pull back and rise for the ending
            cam, t = _cam("c", 28, (gx, -9, 4.0), (gx, 0, 3.4))
            _move(cam, f0, f1, (gx, -9, 4.0), (gx, -19, 11.0))
            t.location = (gx, 0, 3.4)
            t.keyframe_insert("location", frame=f0)
            t.location = (gx, 2, 2.0)
            t.keyframe_insert("location", frame=f1)
        if effect == "shake" and shot not in ("punch",):
            _handheld(t, f0, f1, 0.22, index * 13 + j)
        m = sc.timeline_markers.new(f"shot{j}", frame=f0)
        m.camera = cam
        cams.append(cam)
    sc.camera = cams[0]
    return cams
