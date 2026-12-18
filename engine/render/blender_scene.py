"""Runs INSIDE Blender (not importable from normal Python):

  blender -b --factory-startup --python engine/render/blender_scene.py -- program.json report.json

program.json (written by pipeline_blender.py):
  mode      "probe"  : build + pose at `times`, render low-res test stills, report errors / anchors / stats   (the self-review input)
            "render" : bake the animation to keyframes (motion blur needs real velocity), render the JPEG sequence + anchors' screen path
  w,h,fps,durationSec, samples, engine ("EEVEE"|"CYCLES"), style (preset dict), palette, code (Python scene code), tracks, camera, callouts,
  requiredAnchors, requiredTracks, assets {hdri, textures{kind:{maps}}, models{name:path}}, out_dir, times (probe), seed

Scene code contract (Z up, metres, floor at z=0, hero fits about 3 x 3 x 2 around the origin):
  def build(ctx): create everything once; ctx.anchor('name', obj_or_[x,y,z], [dx,dy,dz])
  def update(ctx): PURE function of ctx.t (assign absolute poses; never accumulate); ctx.T('track') -> director value
  ends with nothing special: build and update are looked up by name.  K is the toolkit documented in prompts_blender.API_DOC.
Everything in the stage (world, HDRI, lights, floor, camera, DoF, shake, motion blur, bloom, colour management) is done HERE, not by the model.
Ultra-fine detail is ENFORCED after build(): every mesh gets a bevel, every material gets micro-bump + roughness variation.

Cinema helpers on the kit (Zack-style 3D): K.xray / K.cutaway (translucent anatomical cross-sections), K.studio_light (three-point + HDRI),
K.cam_rig (dolly zoom, tracking truck, handheld / impact shake) and K.focus (depth-of-field focus + rack focus).
Hardware: program.json "gpu" = "OPTIX" | "CUDA" | "" (decided by engine/render/hardware.py). With a GPU Cycles renders on it, without one it
falls back to an optimised Cycles-CPU / EEVEE setup. Both denoise; motion blur follows program.json "motion_blur". No software-GL override here.
Limits (relaxed): 350 lines of scene code, 2500 objects, 2.5 M triangles - memory is purged after build and before every render.
"""
import ast
import gc
import json
import math
import os
import random
import sys
import time
import traceback

import bmesh
import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Euler, Matrix, Quaternion, Vector

MAX_LINES, MAX_OBJECTS, MAX_TRIS = 350, 2500, 2_500_000
BEVEL_BUDGET = 1400                      # bevel modifiers are the costliest "free" detail: beyond this only the biggest meshes get one
ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
PROG = json.load(open(ARGS[0], encoding="utf-8"))
REPORT = ARGS[1]
SCENE = bpy.context.scene
ERRORS, WARNINGS = [], []
HW = {"device": "CPU", "backend": "", "denoiser": ""}      # filled by setup_render(), written into the report
# camera rig layered ON TOP of the director's camera (see Kit.cam_rig / Kit.focus). All values are optional.
RIG = {"dolly_zoom": None, "track": None, "shake": None, "shake_hits": [], "hit_amp": 0.03, "focus_keys": [], "rack": 0.6, "fstop": None}
T0 = time.time()


def _set(o, name, val):
    try:
        setattr(o, name, val)
        return True
    except Exception:  # noqa: BLE001 - property renamed between Blender versions
        return False


def hexc(h, a=1.0):
    h = str(h or "#888888").lstrip("#")
    if len(h) != 6:
        h = "888888"
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4          # sRGB -> linear
    return (f(r), f(g), f(b), a)


def _in(node, *names):
    for n in names:
        if n in node.inputs:
            return node.inputs[n]
    return None


def _val(node, names, v):
    s = _in(node, *([names] if isinstance(names, str) else names))
    if s is not None:
        try:
            s.default_value = v
        except Exception:  # noqa: BLE001
            pass
    return s


# ------------------------------------------------------------------ easing / director maths ----
EASE = {"linear": lambda t: t, "in": lambda t: t * t * t, "out": lambda t: 1 - (1 - t) ** 3,
        "inOut": lambda t: 4 * t * t * t if t < 0.5 else 1 - (-2 * t + 2) ** 3 / 2, "soft": lambda t: t * t * (3 - 2 * t),
        "back": lambda t: 1 + 2.70158 * (t - 1) ** 3 + 1.70158 * (t - 1) ** 2}
lerp = lambda a, b, t: a + (b - a) * t                                                  # noqa: E731


def track_value(keys, t):
    if not keys:
        return 0.0
    if t <= keys[0]["t"]:
        return keys[0]["v"]
    if t >= keys[-1]["t"]:
        return keys[-1]["v"]
    for a, b in zip(keys, keys[1:]):
        if a["t"] <= t < b["t"]:
            u = (t - a["t"]) / max(1e-6, b["t"] - a["t"])
            return a["v"] + (b["v"] - a["v"]) * EASE.get(b.get("e"), EASE["inOut"])(u)
    return keys[-1]["v"]


def camera_at(keys, t, resolve):
    R = lambda l: (lambda p: p if p and len(p) == 3 and all(math.isfinite(x) for x in p) else [0, 0, 0.5])(resolve(l))   # noqa: E731
    keys = keys or [{"t": 0, "look": [0, 0, 0.5], "dist": 4, "az": 20, "el": 15, "fov": 35}]
    a = b = keys[0]
    u = 0.0
    if t >= keys[-1]["t"]:
        a = b = keys[-1]
    elif t > keys[0]["t"]:
        for x, y in zip(keys, keys[1:]):
            if x["t"] <= t < y["t"]:
                a, b = x, y
                u = EASE.get(b.get("e"), EASE["inOut"])((t - a["t"]) / max(1e-6, b["t"] - a["t"]))
                break
    la, lb = R(a["look"]), R(b["look"])
    look = [lerp(la[i], lb[i], u) for i in range(3)]
    dist = math.exp(lerp(math.log(max(0.01, a.get("dist", 4))), math.log(max(0.01, b.get("dist", 4))), u))
    az, el = math.radians(lerp(a.get("az", 0), b.get("az", 0), u)), math.radians(lerp(a.get("el", 10), b.get("el", 10), u))
    fov, roll = lerp(a.get("fov", 35), b.get("fov", 35), u), lerp(a.get("roll", 0), b.get("roll", 0), u)
    pos = [look[0] + dist * math.sin(az) * math.cos(el), look[1] - dist * math.cos(az) * math.cos(el), look[2] + dist * math.sin(el)]
    return pos, look, dist, fov, roll


def shake(t, amp):
    """Subtle handheld camera shake: a sum of incommensurate sines (deterministic, smooth)."""
    s = lambda f, p: math.sin(t * f + p)                                                # noqa: E731
    return (amp * (s(5.3, 0.3) + 0.5 * s(11.7, 1.9)), amp * (s(4.1, 2.2) + 0.5 * s(9.3, 0.7)), amp * 0.6 * (s(6.7, 1.1) + 0.5 * s(13.1, 2.5)))


def rig_apply(t, pos, look, fov, rig, resolve_focus=None):
    """Layer the rig on the director's camera. Pure maths (no bpy): returns (pos, look, fov, extra_shake_xyz).
    dolly zoom : the camera moves along its view axis while the lens zooms the opposite way, so the hero keeps its size and the room warps
    track      : a lateral truck (+ optional lift) in the camera's own right / up direction, the look-at follows by `parallax` (0..1)"""
    P, L = Vector(pos), Vector(look)
    fwd = L - P
    if fwd.length < 1e-6:
        return list(pos), list(look), fov, (0.0, 0.0, 0.0)
    fwd.normalize()
    right = fwd.cross(Vector((0, 0, 1)))
    right = right.normalized() if right.length > 1e-4 else Vector((1, 0, 0))
    up = right.cross(fwd).normalized()
    dz = rig.get("dolly_zoom")
    if dz:
        t0, t1 = float(dz.get("t0", 0.0)), float(dz.get("t1", 2.0))
        u = EASE.get(dz.get("ease"), EASE["inOut"])(max(0.0, min(1.0, (t - t0) / max(1e-6, t1 - t0))))
        zoom = max(0.2, min(4.0, float(dz.get("zoom", 1.4))))
        fov2 = max(12.0, min(80.0, fov * zoom ** u))
        k = math.tan(math.radians(fov) / 2) / max(1e-6, math.tan(math.radians(fov2) / 2))   # keeps the subject width constant
        P = L + (P - L) * k
        fov = fov2
    tr = rig.get("track")
    if tr:
        t0, t1 = float(tr.get("t0", 0.0)), float(tr.get("t1", 3.0))
        u = EASE.get(tr.get("ease"), EASE["inOut"])(max(0.0, min(1.0, (t - t0) / max(1e-6, t1 - t0))))
        off = right * float(tr.get("dx", 0.6)) * u + up * float(tr.get("dz", 0.0)) * u
        P, L = P + off, L + off * float(tr.get("parallax", 0.5))
    sx = sy = sz = 0.0
    hits = rig.get("shake_hits") or []
    if hits:
        a = float(rig.get("hit_amp", 0.03))
        for h in hits:
            if t >= h:
                d = math.exp(-(t - h) / 0.14) * a
                sx += d * math.sin((t - h) * 58.0)
                sz += d * math.sin((t - h) * 71.0 + 1.3)
    return list(P), list(L), fov, (sx, sy, sz)


def rig_focus_distance(t, keys, rack, cam_pos, resolve, default):
    """Distance from the camera to the focus target, with smooth rack-focus between keys [(t, anchor), ...]."""
    if not keys:
        return default
    cp = Vector(cam_pos)

    def dist_of(anchor):
        p = resolve(anchor)
        return (Vector(p) - cp).length if p else default
    keys = sorted(keys, key=lambda k: k[0])
    cur = dist_of(keys[0][1])
    for (_, a0), (tk, a1) in zip(keys, keys[1:]):
        u = max(0.0, min(1.0, (t - (tk - rack)) / max(1e-6, rack)))
        if u > 0:
            cur = lerp(dist_of(a0), dist_of(a1), EASE["soft"](u))
    return max(0.05, cur)


# ------------------------------------------------------------------------------------ the kit ----
class Kit:
    def __init__(self, prog):
        self.p = prog
        self.style = prog.get("style", {})
        self.assets = prog.get("assets", {})
        self.detail = float(self.style.get("detail", 1.0))
        self.glow_mats = []
        self.count = 0
        self._mat_cache = {}
        self.floor_obj = None

    # ---- small helpers
    @staticmethod
    def rng(seed=1):
        return random.Random(int(seed))

    smooth = staticmethod(lambda a, b, x: (lambda u: u * u * (3 - 2 * u))(max(0.0, min(1.0, (x - a) / max(1e-9, b - a)))))
    lerp = staticmethod(lerp)
    clamp01 = staticmethod(lambda v: max(0.0, min(1.0, v)))
    pulse = staticmethod(lambda t, speed=1.0, phase=0.0: 0.5 + 0.5 * math.sin(t * speed * 2 * math.pi + phase))

    @staticmethod
    def ease(name, t):
        return EASE.get(name, EASE["inOut"])(max(0.0, min(1.0, t)))

    def _name(self, base):
        self.count += 1
        return f"{base}_{self.count}"

    # ---- materials
    def mat(self, color="#888888", metal=0.0, rough=0.5, coat=0.0, emit=None, emit_strength=0.0, alpha=1.0, micro=1.0, lines=False, name="mat", **_ignored):
        # extra keywords the AI invents (bevel=, plastic=, transmission=, ...) are ignored instead of failing the whole scene
        if "roughness" in _ignored and rough == 0.5:
            rough = _ignored["roughness"]
        if "metallic" in _ignored and metal == 0.0:
            metal = _ignored["metallic"]
        coat = min(float(coat), 0.3)
        if float(metal) < 0.5:
            rough = max(float(rough), 0.3)
        key = None
        m = bpy.data.materials.new(self._name(name))
        m.use_nodes = True
        nt = m.node_tree
        b = nt.nodes.get("Principled BSDF")
        _val(b, "Base Color", hexc(color))
        _val(b, "Metallic", float(metal))
        _val(b, "Roughness", float(rough))
        _val(b, ("Coat Weight", "Clearcoat"), float(coat))
        _val(b, ("Coat Roughness", "Clearcoat Roughness"), 0.08)
        if emit and emit_strength > 0:
            _val(b, ("Emission Color", "Emission"), hexc(emit))
            _val(b, "Emission Strength", float(emit_strength))
            self.glow_mats.append(m)
        if alpha < 1.0:
            _val(b, "Alpha", float(alpha))
            _set(m, "blend_method", "BLEND")
        m["micro"] = float(micro)
        m["rough0"] = float(rough)
        if lines:
            self._grid_lines(m, emit or "#38bdf8")
        return m

    def glow(self, color="#38bdf8", strength=3.0):
        m = self.mat(color="#000000", rough=0.4, emit=color, emit_strength=strength, micro=0.0, name="glow")
        m["glow"] = 1
        return m

    def glass(self, color="#cfe8ff", alpha=0.25, rough=0.03):
        m = self.mat(color=color, rough=rough, alpha=alpha, micro=0.3, name="glass")
        b = m.node_tree.nodes.get("Principled BSDF")
        _val(b, ("Transmission Weight", "Transmission"), 0.9)
        _val(b, "IOR", 1.45)
        return m

    def emit(self, mat, strength):
        """Animate a glow: sets the strength AND keys it on the current frame (so the baked animation carries it)."""
        b = mat.node_tree.nodes.get("Principled BSDF")
        s = _in(b, "Emission Strength")
        if s is not None:
            s.default_value = float(strength)
            try:
                s.keyframe_insert("default_value", frame=SCENE.frame_current)
            except Exception:  # noqa: BLE001
                pass

    def _grid_lines(self, m, color):
        nt = m.node_tree
        b = nt.nodes.get("Principled BSDF")
        tc, br = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeTexBrick")
        for k, v in (("Color1", (0, 0, 0, 1)), ("Color2", (0, 0, 0, 1)), ("Mortar", (1, 1, 1, 1)), ("Scale", 14.0), ("Mortar Size", 0.012), ("Mortar Smooth", 0.1),
                     ("Brick Width", 1.0), ("Row Height", 1.0), ("Bias", 0.0)):
            _val(br, k, v)
        nt.links.new(tc.outputs["Object"], br.inputs["Vector"])
        mul = nt.nodes.new("ShaderNodeMix") if hasattr(bpy.types, "ShaderNodeMix") else None
        if mul:
            mul.data_type = "RGBA"
            mul.blend_type = "MULTIPLY"
            _val(mul, "Factor", 1.0)
            mul.inputs[6].default_value = hexc(color)
            nt.links.new(br.outputs["Color"], mul.inputs[7])
            nt.links.new(mul.outputs[2], _in(b, "Emission Color", "Emission"))
            _val(b, "Emission Strength", 1.6)

    def micro_bump(self, m, scale=None, strength=None):
        """Micro-bump + roughness variation on any Principled material that has no normal input yet."""
        if not m or not m.use_nodes:
            return
        nt = m.node_tree
        b = nt.nodes.get("Principled BSDF")
        if b is None or m.get("glow") or float(m.get("micro", 1.0)) <= 0:
            return
        nrm = _in(b, "Normal")
        if nrm is None or nrm.is_linked:
            return
        k = float(m.get("micro", 1.0)) * self.detail
        tc, n1, n2, bump = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeTexNoise"), nt.nodes.new("ShaderNodeTexNoise"), nt.nodes.new("ShaderNodeBump")
        for n, sc in ((n1, scale or 380.0), (n2, 55.0)):                                  # fine grain + coarse scratches/pores
            nt.links.new(tc.outputs["Object"], n.inputs["Vector"])
            _val(n, "Scale", sc)
            _val(n, "Detail", 9.0)
            _val(n, "Roughness", 0.6)
        add = nt.nodes.new("ShaderNodeMath")
        add.operation = "ADD"
        nt.links.new(n1.outputs["Fac"], add.inputs[0])
        nt.links.new(n2.outputs["Fac"], add.inputs[1])
        nt.links.new(add.outputs[0], bump.inputs["Height"])
        _val(bump, "Strength", min(1.0, (strength or 0.35) * k))
        _val(bump, "Distance", 0.004)
        nt.links.new(bump.outputs["Normal"], nrm)
        rs = _in(b, "Roughness")
        if rs is not None and not rs.is_linked:                                           # roughness map: base value +- noise
            base = float(m.get("rough0", rs.default_value))
            mr = nt.nodes.new("ShaderNodeMapRange")
            _val(mr, "To Min", max(0.02, base - 0.16 * k))
            _val(mr, "To Max", min(1.0, base + 0.16 * k))
            nt.links.new(n2.outputs["Fac"], mr.inputs["Value"])
            nt.links.new(mr.outputs["Result"], rs)

    def surface(self, kind="metal", color=None, scale=1.0, rough=None):
        """PBR surface. Poly Haven maps (downloaded + cached by the pipeline) when present, otherwise a procedural one with the same look."""
        maps = (self.assets.get("textures") or {}).get(kind)
        m = self.mat(color=color or "#8a8f96", metal=1.0 if kind == "metal" else 0.0, rough=rough if rough is not None else 0.45, name="surf_" + kind, micro=0.6)
        if not maps:
            self._proc_surface(m, kind, color, scale)
            return m
        nt = m.node_tree
        b = nt.nodes.get("Principled BSDF")
        tc, mp = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeMapping")
        nt.links.new(tc.outputs["Object"], mp.inputs["Vector"])
        _val(mp, "Scale", (scale, scale, scale))

        def img(path, noncolor):
            n = nt.nodes.new("ShaderNodeTexImage")
            n.image = bpy.data.images.load(path, check_existing=True)
            n.projection, n.projection_blend = "BOX", 0.25                                  # no UVs needed
            if noncolor:
                n.image.colorspace_settings.name = "Non-Color"
            nt.links.new(mp.outputs["Vector"], n.inputs["Vector"])
            return n
        if maps.get("diff"):
            d = img(maps["diff"], False)
            if color:                                                                       # tint: multiply the texture by the wanted colour
                mx = nt.nodes.new("ShaderNodeMix")
                mx.data_type, mx.blend_type = "RGBA", "MULTIPLY"
                _val(mx, "Factor", 0.35)
                mx.inputs[7].default_value = hexc(color)
                nt.links.new(d.outputs["Color"], mx.inputs[6])
                nt.links.new(mx.outputs[2], _in(b, "Base Color"))
            else:
                nt.links.new(d.outputs["Color"], _in(b, "Base Color"))
        if maps.get("rough"):
            nt.links.new(img(maps["rough"], True).outputs["Color"], _in(b, "Roughness"))
        if maps.get("nor"):
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nt.links.new(img(maps["nor"], True).outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], _in(b, "Normal"))
        m["rough0"] = 0.5
        return m

    def _proc_surface(self, m, kind, color, scale):
        nt = m.node_tree
        b = nt.nodes.get("Principled BSDF")
        base = {"metal": "#9aa3ad", "concrete": "#8d8d88", "soil": "#4a3524", "grass": "#3f6b2a", "rock": "#6d675f", "wood": "#7a5230", "water": "#1d4f6e", "plastic": "#d8d8d8"}.get(kind, "#888888")
        tc, n1 = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeTexNoise")
        nt.links.new(tc.outputs["Object"], n1.inputs["Vector"])
        _val(n1, "Scale", 6.0 * scale)
        _val(n1, "Detail", 12.0)
        cr = nt.nodes.new("ShaderNodeValToRGB")
        c0, c1 = hexc(color or base), hexc(color or base)
        c0 = tuple(x * 0.55 for x in c0[:3]) + (1,)
        cr.color_ramp.elements[0].color = c0
        cr.color_ramp.elements[1].color = c1
        nt.links.new(n1.outputs["Fac"], cr.inputs["Fac"])
        nt.links.new(cr.outputs["Color"], _in(b, "Base Color"))
        _val(b, "Metallic", 1.0 if kind == "metal" else 0.0)
        _val(b, "Roughness", {"metal": 0.32, "water": 0.05, "plastic": 0.4}.get(kind, 0.85))
        m["rough0"] = {"metal": 0.32, "water": 0.05, "plastic": 0.4}.get(kind, 0.85)

    # ---- geometry (real dimensions in the mesh: scale stays 1 so object-space textures keep their size)
    def _obj(self, name, bm, mat, loc, rot, parent, bevel, smooth=True):
        me = bpy.data.meshes.new(self._name(name))
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(self._name(name), me)
        SCENE.collection.objects.link(o)
        if smooth:
            for pl in me.polygons:
                pl.use_smooth = True
        if mat is not None:
            me.materials.append(mat)
        o.location, o.rotation_euler = Vector(loc), Euler([math.radians(a) for a in rot])
        if parent is not None:
            o.parent = parent
        if bevel is not None:
            o["bevel"] = float(bevel)
        return o

    def box(self, w, d, h, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="box", bevel=None, parent=None):
        bm = bmesh.new()
        bmesh.ops.create_cube(bm, size=1.0)
        for v in bm.verts:
            v.co.x *= w
            v.co.y *= d
            v.co.z *= h
        return self._obj(name, bm, mat, loc, rot, parent, bevel, smooth=False)

    def cyl(self, r, h, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="cyl", bevel=None, parent=None, seg=48):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r, radius2=r, depth=h)
        return self._obj(name, bm, mat, loc, rot, parent, bevel)

    def cone(self, r1, r2, h, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="cone", bevel=None, parent=None, seg=48):
        bm = bmesh.new()
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=seg, radius1=r1, radius2=max(1e-4, r2), depth=h)
        return self._obj(name, bm, mat, loc, rot, parent, bevel)

    def sphere(self, r, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="sph", parent=None, seg=40):
        bm = bmesh.new()
        bmesh.ops.create_uvsphere(bm, u_segments=seg, v_segments=max(8, seg // 2), radius=r)
        return self._obj(name, bm, mat, loc, rot, parent, None)

    def plane(self, w, d, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="plane", parent=None):
        bm = bmesh.new()
        bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=0.5)
        for v in bm.verts:
            v.co.x *= 2 * w
            v.co.y *= 2 * d
        o = self._obj(name, bm, mat, loc, rot, parent, None, smooth=False)
        o["no_detail"] = 1
        return o

    def torus(self, R, r, mat=None, loc=(0, 0, 0), rot=(0, 0, 0), name="torus", parent=None, seg=48, rseg=16):
        bm = bmesh.new()
        verts = []
        for i in range(seg):
            a = 2 * math.pi * i / seg
            ring = []
            for j in range(rseg):
                bq = 2 * math.pi * j / rseg
                ring.append(bm.verts.new(((R + r * math.cos(bq)) * math.cos(a), (R + r * math.cos(bq)) * math.sin(a), r * math.sin(bq))))
            verts.append(ring)
        for i in range(seg):
            for j in range(rseg):
                bm.faces.new((verts[i][j], verts[(i + 1) % seg][j], verts[(i + 1) % seg][(j + 1) % rseg], verts[i][(j + 1) % rseg]))
        return self._obj(name, bm, mat, loc, rot, parent, None)

    def tube(self, pts, r=None, mat=None, *extra, name="tube", parent=None, **kw):
        # tolerant: the AI often writes radius=, width=, thickness=, or appends loc/rot/name/parent positionally
        for k in ("radius", "width", "thickness", "rad"):
            if r is None and kw.get(k) is not None:
                r = kw[k] * (0.5 if k in ("width", "thickness") else 1.0)
        if r is None:
            r = 0.01
        if mat is not None and not hasattr(mat, "node_tree"):      # K.tube(pts, r, loc, ...) with the material missing
            extra, mat = (mat,) + tuple(extra), kw.get("mat")
        for x in extra:
            if isinstance(x, str):
                name = x
            elif isinstance(x, bpy.types.Object):
                parent = x
        if kw.get("name"):
            name = kw["name"]
        if kw.get("parent") is not None:
            parent = kw["parent"]
        cu = bpy.data.curves.new(self._name(name), "CURVE")
        cu.dimensions = "3D"
        cu.bevel_depth, cu.bevel_resolution = float(r), 4
        sp = cu.splines.new("POLY")
        sp.points.add(len(pts) - 1)
        for p, q in zip(sp.points, pts):
            p.co = (q[0], q[1], q[2], 1.0)
        o = bpy.data.objects.new(self._name(name), cu)
        SCENE.collection.objects.link(o)
        if mat is not None:
            cu.materials.append(mat)
        if parent is not None:
            o.parent = parent
        o["no_detail"] = 1
        return o

    def group(self, name="group", loc=(0, 0, 0), parent=None):
        o = bpy.data.objects.new(self._name(name), None)
        SCENE.collection.objects.link(o)
        o.location = Vector(loc)
        if parent is not None:
            o.parent = parent
        return o

    def text(self, s, size=0.2, mat=None, loc=(0, 0, 0), rot=(90, 0, 0), name="text", parent=None):
        """Latin letters and digits only (Bangla is drawn by the 2-D overlay)."""
        cu = bpy.data.curves.new(self._name(name), "FONT")
        cu.body, cu.size, cu.extrude, cu.align_x = str(s)[:24], size, size * 0.06, "CENTER"
        o = bpy.data.objects.new(self._name(name), cu)
        SCENE.collection.objects.link(o)
        o.location, o.rotation_euler = Vector(loc), Euler([math.radians(a) for a in rot])
        if mat is not None:
            cu.materials.append(mat)
        if parent is not None:
            o.parent = parent
        o["no_detail"] = 1
        return o

    def model(self, name, size=1.0, loc=(0, 0, 0), rot=(0, 0, 0)):
        """Real CC0 Poly Haven glTF (downloaded by the pipeline). Returns a group scaled so its largest side = size, or None if not available."""
        path = (self.assets.get("models") or {}).get(name)
        if not path or not os.path.exists(path):
            return None
        before = set(bpy.data.objects)
        try:
            bpy.ops.import_scene.gltf(filepath=path)
        except Exception as e:  # noqa: BLE001
            WARNINGS.append(f"model {name}: import failed ({str(e)[:100]})")
            return None
        new = [o for o in bpy.data.objects if o not in before]
        g = self.group("model_" + name, loc)
        for o in new:
            if o.parent is None:
                o.parent = g
        bpy.context.view_layer.update()
        pts = [o.matrix_world @ Vector(c) for o in new if o.type == "MESH" for c in o.bound_box]
        if pts:
            lo = Vector((min(p.x for p in pts), min(p.y for p in pts), min(p.z for p in pts)))
            hi = Vector((max(p.x for p in pts), max(p.y for p in pts), max(p.z for p in pts)))
            ext = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z) or 1.0
            s = size / ext
            g.scale = (s, s, s)
            g.location = Vector(loc) - Vector((((lo.x + hi.x) / 2) * s, ((lo.y + hi.y) / 2) * s, lo.z * s))
        g.rotation_euler = Euler([math.radians(a) for a in rot])
        for o in new:
            o["no_detail"] = 1                                                              # imported models already carry their own detail
        return g

    # ---- fine detail helpers
    def screws(self, obj, n=4, r=None, inset=0.07, z=None, name="screw"):
        """Tiny slotted screws in the corners of a box's top face."""
        dx, dy, dz = obj.dimensions if obj.dimensions.length > 0 else (1, 1, 0.1)
        r = r or max(0.004, min(dx, dy) * 0.022)
        zt = (dz / 2 if z is None else z)
        m = self.mat("#b8bec6", metal=1.0, rough=0.28, micro=0.5, name="screwmat")
        slot = self.mat("#0b0d10", rough=0.9, micro=0.0, name="slotmat")
        pos = [(sx * (dx / 2 - inset), sy * (dy / 2 - inset)) for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))][:max(1, min(4, n))]
        out = []
        for x, y in pos:
            s = self.cyl(r, r * 0.55, m, (x, y, zt + r * 0.27), name=name, parent=obj, seg=20, bevel=r * 0.18)
            s["no_detail"] = 1
            k = self.box(r * 1.7, r * 0.28, r * 0.12, slot, (x, y, zt + r * 0.56), name=name + "_slot", parent=obj)
            k["no_detail"] = 1
            out += [s, k]
        return out

    def circuit(self, parent, w, d, z=0.0, seed=1, density=1.0, color="#c58a2d"):
        """Micro-circuit: copper traces, vias and tiny SMD parts (linked duplicates) on a w x d plate whose top face is at z."""
        rg = self.rng(seed)
        cu = self.mat(color, metal=1.0, rough=0.3, micro=0.6, name="copper")
        blk = self.mat("#111418", rough=0.35, coat=0.4, micro=0.8, name="chip")
        gold = self.mat("#d6b04a", metal=1.0, rough=0.22, micro=0.4, name="gold")
        out, th = [], max(0.0015, min(w, d) * 0.004)
        for _ in range(int(26 * density)):                                                  # L-shaped traces
            x0, y0 = rg.uniform(-w * 0.45, w * 0.45), rg.uniform(-d * 0.45, d * 0.45)
            x1, y1 = rg.uniform(-w * 0.45, w * 0.45), y0
            t1 = self.box(abs(x1 - x0) + th, th * 1.4, th * 0.6, cu, ((x0 + x1) / 2, y0, z + th * 0.3), name="trace", parent=parent)
            t2 = self.box(th * 1.4, abs(y1 - rg.uniform(-d * 0.45, d * 0.45)) + th, th * 0.6, cu, (x1, y0 + rg.uniform(-d * 0.1, d * 0.1), z + th * 0.3), name="trace", parent=parent)
            out += [t1, t2]
        proto = self.box(w * 0.03, w * 0.016, w * 0.012, blk, (0, 0, -9), name="smd_proto", parent=parent)
        for i in range(int(40 * density)):                                                  # SMD resistors / chips: linked duplicates (shared mesh)
            o = bpy.data.objects.new(self._name("smd"), proto.data)
            SCENE.collection.objects.link(o)
            o.parent = parent
            o.location = (rg.uniform(-w * 0.44, w * 0.44), rg.uniform(-d * 0.44, d * 0.44), z + w * 0.006)
            o.rotation_euler.z = rg.choice((0, math.pi / 2))
            o["no_detail"] = 1
            out.append(o)
        proto.location.z = -9
        for i in range(int(30 * density)):                                                  # gold vias
            v = self.cyl(th * 1.6, th * 0.8, gold, (rg.uniform(-w * 0.45, w * 0.45), rg.uniform(-d * 0.45, d * 0.45), z + th * 0.4), name="via", parent=parent, seg=12)
            v["no_detail"] = 1
            out.append(v)
        return out

    def scatter(self, proto, count=40, area=(-3, -3, 3, 3), seed=1, scale=(0.8, 1.25), z=0.0, jitter_rot=True):
        rg = self.rng(seed)
        out = []
        for i in range(int(min(count, 600))):
            o = bpy.data.objects.new(self._name("sc"), proto.data)
            SCENE.collection.objects.link(o)
            s = rg.uniform(*scale)
            o.location = (rg.uniform(area[0], area[2]), rg.uniform(area[1], area[3]), z)
            o.scale = (s, s, s * rg.uniform(0.85, 1.2))
            if jitter_rot:
                o.rotation_euler.z = rg.uniform(0, 6.283)
            o["no_detail"] = 1
            out.append(o)
        return out

    def bars(self, values, width=0.5, gap=0.25, height=2.0, colors=None, mat=None, loc=(0, 0, 0)):
        """3-D bar chart. Returns bars; animate with K.grow(bar, p). Bar i is centred along X."""
        mx = max(values) or 1.0
        n = len(values)
        x0 = -(n - 1) * (width + gap) / 2
        out = []
        for i, v in enumerate(values):
            h = max(0.02, height * v / mx)
            col = (colors or ["#38bdf8", "#fb923c", "#34d399", "#f472b6", "#fbbf24"])[i % 5] if not mat else None
            bm_ = mat or self.mat(col, metal=0.15, rough=0.25, coat=0.6, name="bar")
            b = self.box(width, width, h, bm_, (loc[0] + x0 + i * (width + gap), loc[1], loc[2] + h / 2), name="bar", bevel=width * 0.06)
            b["h"], b["z0"] = h, loc[2]
            out.append(b)
        return out

    @staticmethod
    def grow(bar, p):
        p = max(0.001, min(1.0, p))
        h = bar["h"] * p
        bar.scale.z = p
        bar.location.z = bar["z0"] + h / 2

    def figure(self, shirt="#3b82f6", skin="#c68b5e", loc=(0, 0, 0), rot=(0, 0, 0), scale=1.0):
        """Stylised mannequin (capsule limbs) for emotional scenes. Returns dict of parts; pose with K.pose()."""
        ms, mk = self.mat(shirt, rough=0.7, micro=0.8, name="shirt"), self.mat(skin, rough=0.55, micro=0.5, name="skin")
        root = self.group("figure", loc)
        root.rotation_euler = Euler([math.radians(a) for a in rot])
        root.scale = (scale, scale, scale)
        torso = self.cyl(0.19, 0.62, ms, (0, 0, 1.12), parent=root, name="torso", bevel=0.05)
        head = self.sphere(0.13, mk, (0, 0, 1.58), parent=root, name="head")
        arms = []
        for sx in (-1, 1):
            piv = self.group("shoulder", (sx * 0.23, 0, 1.38), parent=root)
            self.cyl(0.05, 0.52, ms, (0, 0, -0.26), parent=piv, name="arm", bevel=0.02)
            self.sphere(0.055, mk, (0, 0, -0.55), parent=piv, name="hand")
            arms.append(piv)
        for sx in (-1, 1):
            self.cyl(0.075, 0.78, self.mat("#26303f", rough=0.8, micro=0.8, name="pants"), (sx * 0.09, 0, 0.4), parent=root, name="leg", bevel=0.03)
        return {"root": root, "head": head, "arm_l": arms[0], "arm_r": arms[1], "torso": torso}

    @staticmethod
    def pose(fig, arm_l=0, arm_r=0, head_tilt=0, lean=0, turn=0):
        """Angles in degrees: arms swing sideways (0 = hanging), head nods, torso leans forward."""
        fig["arm_l"].rotation_euler = Euler((math.radians(lean), 0, math.radians(-arm_l)))
        fig["arm_r"].rotation_euler = Euler((math.radians(lean), 0, math.radians(arm_r)))
        fig["head"].rotation_euler = Euler((math.radians(head_tilt), 0, math.radians(turn)))
        fig["torso"].rotation_euler = Euler((math.radians(lean), 0, 0))

    # ---- motion helpers (stateless: call every frame with an absolute progress p)
    @staticmethod
    def explode(objs, gap=0.4, p=0.0, axis="z", centre=True):
        n = len(objs)
        for i, o in enumerate(objs):
            if "_base" not in o:
                o["_base"] = list(o.location)
            k = i - (n - 1) / 2 if centre else i
            loc = list(o["_base"])
            loc["xyz".index(axis)] += k * gap * p
            o.location = loc

    @staticmethod
    def slide(obj, delta, p):
        if "_base" not in obj:
            obj["_base"] = list(obj.location)
        b = obj["_base"]
        obj.location = (b[0] + delta[0] * p, b[1] + delta[1] * p, b[2] + delta[2] * p)

    def flow(self, pts, count=40, size=0.02, color="#7dd3fc", speed=0.25, spread=0.01, seed=1):
        """Glowing particles travelling along a polyline. Returns an object with update(t)."""
        rg = self.rng(seed)
        gm = self.glow(color, 6.0)
        proto = self.sphere(size, gm, (0, 0, -99), name="flow_proto", seg=12)
        proto["no_detail"] = 1
        parts = []
        for i in range(int(min(count, 120))):
            o = bpy.data.objects.new(self._name("flow"), proto.data)
            SCENE.collection.objects.link(o)
            o["no_detail"] = 1
            parts.append((o, rg.random(), (rg.uniform(-spread, spread), rg.uniform(-spread, spread), rg.uniform(-spread, spread))))
        seglen = [Vector(b) - Vector(a) for a, b in zip(pts, pts[1:])]
        lens = [v.length for v in seglen]
        total = sum(lens) or 1.0

        class F:
            objects = [x[0] for x in parts]

            @staticmethod
            def update(t):
                for o, ph, j in parts:
                    u = ((t * speed + ph) % 1.0) * total
                    for a, v, L in zip(pts, seglen, lens):
                        if u <= L or L == lens[-1]:
                            q = Vector(a) + v * (min(u, L) / max(L, 1e-9))
                            o.location = (q.x + j[0], q.y + j[1], q.z + j[2])
                            break
                        u -= L
        return F

    def light(self, kind="AREA", loc=(0, 0, 3), energy=500, color="#ffffff", size=2.0, target=None, name="light"):
        ld = bpy.data.lights.new(self._name(name), kind)
        ld.energy, ld.color = float(energy), hexc(color)[:3]
        if kind == "AREA":
            ld.size = size
        elif kind == "SUN":
            ld.angle = math.radians(size)
        elif hasattr(ld, "shadow_soft_size"):
            ld.shadow_soft_size = size
        o = bpy.data.objects.new(self._name(name), ld)
        SCENE.collection.objects.link(o)
        o.location = Vector(loc)
        if target is not None:
            tv = target.matrix_world.translation if isinstance(target, bpy.types.Object) else Vector(target)
            d = Vector(tv) - Vector(loc)
            o.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
        return o

    # ---- CINEMA: X-ray / cutaway shaders ---------------------------------------------------------------------------------
    def xray(self, target=None, color="#38bdf8", opacity=0.12, rim=2.6, core="#06121c", name="xray"):
        """Translucent X-ray shell: transparent in the middle, glowing at the silhouette (fresnel), so the parts INSIDE stay visible.
        target = object / list of objects whose materials are replaced (None: just return the material). opacity = how solid the
        centre is (0 = glass-clear .. 1 = opaque). Fade it in a scene with K.xray_fade(mat, p) from update() (p 0 = solid body, 1 = X-ray)."""
        m = self.mat(color="#000000", rough=0.35, name=name, micro=0.0)
        m["xray"], m["x_op"] = 1, float(opacity)
        nt = m.node_tree
        out, pr = nt.nodes.get("Material Output"), nt.nodes.get("Principled BSDF")
        _val(pr, "Base Color", hexc(core))
        _val(pr, "Roughness", 0.5)
        lw, mr = nt.nodes.new("ShaderNodeLayerWeight"), nt.nodes.new("ShaderNodeMapRange")
        _val(lw, "Blend", 0.25)
        nt.links.new(lw.outputs["Fresnel"], mr.inputs["Value"])
        _val(mr, "From Min", 0.0)
        _val(mr, "From Max", 1.0)
        _val(mr, "To Min", float(opacity))
        _val(mr, "To Max", 1.0)
        em, tr, add, mix = (nt.nodes.new("ShaderNodeEmission"), nt.nodes.new("ShaderNodeBsdfTransparent"),
                            nt.nodes.new("ShaderNodeAddShader"), nt.nodes.new("ShaderNodeMixShader"))
        _val(em, "Color", hexc(color))
        mulr = nt.nodes.new("ShaderNodeMath")
        mulr.operation = "MULTIPLY"
        nt.links.new(lw.outputs["Fresnel"], mulr.inputs[0])
        mulr.inputs[1].default_value = float(rim)
        nt.links.new(mulr.outputs[0], em.inputs["Strength"])
        nt.links.new(pr.outputs["BSDF"], add.inputs[0])
        nt.links.new(em.outputs["Emission"], add.inputs[1])
        nt.links.new(mr.outputs["Result"], mix.inputs["Fac"])
        nt.links.new(tr.outputs["BSDF"], mix.inputs[1])
        nt.links.new(add.outputs["Shader"], mix.inputs[2])
        nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])
        m["x_node"] = mr.name
        for prop, val in (("blend_method", "BLEND"), ("surface_render_method", "BLENDED"), ("show_transparent_back", False), ("use_backface_culling", False)):
            _set(m, prop, val)
        if target is not None:
            for o in (target if isinstance(target, (list, tuple)) else [target]):
                if getattr(o, "data", None) is not None and hasattr(o.data, "materials"):
                    o.data.materials.clear()
                    o.data.materials.append(m)
        return m

    def xray_fade(self, mat, p):
        """p = 0 -> the shell is solid, p = 1 -> full X-ray. Keyed on the current frame so the baked animation carries it."""
        try:
            node = mat.node_tree.nodes[mat["x_node"]]
            s = node.inputs["To Min"]
            s.default_value = lerp(1.0, float(mat.get("x_op", 0.12)), max(0.0, min(1.0, float(p))))
            try:
                s.keyframe_insert("default_value", frame=SCENE.frame_current)
            except Exception:  # noqa: BLE001
                pass
        except Exception:  # noqa: BLE001 - a missing node must never kill update()
            pass

    def cutaway(self, obj, axis="y", offset=0.0, keep_negative=True, size=8.0):
        """Slice a mesh open (boolean difference with an invisible box that is parented to it, so it follows explode / rotate)."""
        ax = "xyz".index(axis.lower())
        loc = [0.0, 0.0, 0.0]
        loc[ax] = offset + (size / 2 if keep_negative else -size / 2)           # the cutter fills the half-space that is removed
        cutter = self.box(size, size, size, None, tuple(loc), name="cutter", parent=obj)
        cutter["no_detail"] = 1
        cutter.hide_render = True
        _set(cutter, "display_type", "WIRE")
        md = obj.modifiers.new("cutaway", "BOOLEAN")
        _set(md, "operation", "DIFFERENCE")
        _set(md, "operand_type", "OBJECT")
        md.object = cutter
        _set(md, "solver", "FAST")
        return cutter

    # ---- CINEMA: three-point + HDRI studio light ---------------------------------------------------------------------------
    def studio_light(self, target=(0, 0, 0.8), key=1.0, fill=0.35, rim=1.1, key_color="#fff1e0", fill_color="#9ec5ff", rim_color=None,
                     hdri=None, radius=4.5, replace=True):
        """Key (warm, front-right, high) + fill (cool, front-left, soft) + rim / back light (accent colour, behind and above) around `target`,
        plus an optional HDRI strength (reflections / ambient). replace=True removes the stage's default lights first. Returns the 3 lights."""
        tv = target.matrix_world.translation.copy() if isinstance(target, bpy.types.Object) else Vector(target)
        if replace:
            for o in list(SCENE.objects):
                if o.type == "LIGHT" and o.name.startswith("stage"):
                    bpy.data.objects.remove(o, do_unlink=True)
        accent = rim_color or (self.p.get("palette") or {}).get("accent") or "#38bdf8"
        R = float(radius)
        lights = {
            "key": self.light("AREA", (tv.x + R * 0.80, tv.y - R * 0.90, tv.z + R * 0.90), 950 * key, key_color, 2.4, tv, name="studio_key"),
            "fill": self.light("AREA", (tv.x - R * 0.90, tv.y - R * 0.60, tv.z + R * 0.35), 380 * fill, fill_color, 4.0, tv, name="studio_fill"),
            "rim": self.light("AREA", (tv.x - R * 0.30, tv.y + R * 0.90, tv.z + R * 0.75), 1300 * rim, accent, 1.8, tv, name="studio_rim")}
        if hdri is not None and SCENE.world and SCENE.world.use_nodes:
            for n in SCENE.world.node_tree.nodes:
                if n.type == "BACKGROUND":
                    _val(n, "Strength", float(hdri))
        return lights

    # ---- CINEMA: camera rig + depth of field -------------------------------------------------------------------------------
    def cam_rig(self, profile=None, dolly_zoom=None, track=None, shake=None, shake_hits=None, hit_amp=None, focus=None, fstop=None):
        """Dynamic camera layered on the director's plan (the director still aims the camera; the rig adds cinema moves on top).
          profile    'hook' (dolly zoom over the first 2 s + soft handheld) | 'steady' | 'impact' (shake hits) | 'truck' (slow lateral track)
          dolly_zoom {t0, t1, zoom}   zoom > 1: camera pushes in while the lens widens (vertigo); < 1: pulls back while the lens tightens
          track      {t0, t1, dx, dz, parallax}   lateral truck in metres
          shake      handheld amplitude in metres (0.002 subtle .. 0.01 documentary); shake_hits = [t, ...] decaying impacts (e.g. a bass drop)
          focus      anchor name to keep in focus;  fstop  aperture (1.4 very shallow .. 8 deep)"""
        presets = {"hook": {"dolly_zoom": {"t0": 0.0, "t1": 2.0, "zoom": 1.35}, "shake": 0.0035, "shake_hits": [0.05]},
                   "impact": {"shake": 0.003, "shake_hits": [0.05]}, "truck": {"track": {"t0": 0.0, "t1": 4.0, "dx": 0.7, "parallax": 0.6}, "shake": 0.0025},
                   "steady": {"shake": 0.0015}}
        cfg = dict(presets.get(profile or "", {}))
        for k, v in (("dolly_zoom", dolly_zoom), ("track", track), ("shake", shake), ("shake_hits", shake_hits), ("hit_amp", hit_amp)):
            if v is not None:
                cfg[k] = v
        for k, v in cfg.items():
            if k == "dolly_zoom" and v is not None:
                v = dict(v) if isinstance(v, dict) else ({"t0": v[0], "t1": v[1], "zoom": v[2]} if isinstance(v, (list, tuple)) and len(v) == 3 else {"t0": 0.0, "t1": 2.0, "zoom": 1.35})
            elif k == "track" and isinstance(v, (list, tuple)):
                v = {"t0": v[0], "t1": v[1], "dx": v[2]}
            elif k == "shake_hits":
                v = [float(x) for x in (v or [])][:12]
            RIG[k] = v
        if focus is not None or fstop is not None:
            self.focus(focus, fstop)
        return RIG

    def focus(self, anchor=None, fstop=None, keys=None, rack=None):
        """Depth-of-field control. anchor: keep this anchor sharp (everything else falls off with the f-stop). keys=[(t, anchor), ...]
        racks focus from one anchor to the next over `rack` seconds (default 0.6) before each key time. fstop: 1.4 .. 8."""
        if keys:
            RIG["focus_keys"] = [(float(t), str(a)) for t, a in keys][:8]
        elif anchor is not None:
            RIG["focus_keys"] = [(0.0, str(anchor))]
        if rack is not None:
            RIG["rack"] = max(0.1, float(rack))
        if fstop is not None:
            RIG["fstop"] = max(0.8, min(22.0, float(fstop)))
        return RIG

    dof = focus                                                  # alias: K.dof(anchor, fstop)

    # ---- ENFORCED micro-detail (runs after build, whatever the model wrote)
    def enforce_detail(self):
        stats = {"bevel": 0, "bump": 0, "meshes": 0, "bevel_skipped": 0}
        for o in list(SCENE.objects):
            if o.type != "MESH" or o.get("no_detail"):
                continue
            stats["meshes"] += 1
            if o.name.startswith("FLOOR"):
                continue
            if stats["bevel"] >= BEVEL_BUDGET and len(o.data.polygons) > 400:     # huge scenes: keep the bevel for small / hero meshes only
                stats["bevel_skipped"] += 1
                continue
            if not any(md.type == "BEVEL" for md in o.modifiers) and len(o.data.polygons) < 30000:
                dims = [x for x in o.dimensions if x > 1e-5]
                if dims:
                    w = float(o.get("bevel") or min(0.03, max(0.0006, min(dims) * 0.045 * self.detail)))
                    md = o.modifiers.new("fine_bevel", "BEVEL")
                    md.width, md.segments = w, 3
                    _set(md, "limit_method", "ANGLE")
                    _set(md, "angle_limit", math.radians(32))
                    stats["bevel"] += 1
        for m in bpy.data.materials:
            if m.users and m.use_nodes:
                before = len(m.node_tree.nodes)
                self.micro_bump(m)
                stats["bump"] += 1 if len(m.node_tree.nodes) > before else 0
        return stats


K = Kit(PROG)
try:
    K.cam_rig(**(PROG.get("style", {}).get("rig") or {}))              # the style preset (e.g. zack_3d: dolly-zoom hook) sets the default rig
except Exception as _e:  # noqa: BLE001
    WARNINGS.append(f"style rig ignored ({str(_e)[:80]})")


# ------------------------------------------------------------------------------------- stage ----
def configure_cycles(c):
    """Cycles on the best device: an NVIDIA GPU (OPTIX, else CUDA) when program.json says so / one is found, otherwise an optimised CPU
    setup. Always denoised. Never raises: any device problem degrades to CPU."""
    want = str(PROG.get("gpu") or "").upper()
    used = "CPU"
    if want in ("OPTIX", "CUDA", "AUTO"):
        try:
            prefs = bpy.context.preferences.addons["cycles"].preferences
            for dev_type in ([want] if want in ("OPTIX", "CUDA") else ["OPTIX", "CUDA"]):
                if not _set(prefs, "compute_device_type", dev_type):
                    continue
                try:
                    prefs.get_devices()
                except Exception:  # noqa: BLE001 - the refresh call was renamed between Blender versions
                    try:
                        prefs.refresh_devices()
                    except Exception:  # noqa: BLE001
                        pass
                gpus = [d for d in prefs.devices if d.type == dev_type]
                if gpus:
                    for d in prefs.devices:
                        d.use = d.type == dev_type              # GPU only: a CPU in the mix only slows the tiles down
                    used = dev_type
                    break
        except Exception as e:  # noqa: BLE001
            WARNINGS.append(f"GPU setup failed, CPU used ({str(e)[:90]})")
    c.device = "GPU" if used != "CPU" else "CPU"
    c.samples = int(PROG.get("samples", 24))
    _set(c, "use_adaptive_sampling", True)
    _set(c, "adaptive_threshold", 0.02 if used != "CPU" else 0.04)
    _set(c, "use_denoising", True)                                  # denoising lets a low sample count look clean (also with motion blur)
    den = "OPTIX" if used == "OPTIX" else "OPENIMAGEDENOISE"
    _set(c, "denoiser", den)
    _set(c, "denoising_use_gpu", used != "CPU")
    if used == "CPU":                                               # optimised CPU path: fewer bounces, no caustics, persistent BVH
        _set(c, "max_bounces", 4)
        _set(c, "diffuse_bounces", 2)
        _set(c, "glossy_bounces", 3)
        _set(c, "transmission_bounces", 4)
        _set(c, "transparent_max_bounces", 6)
        _set(c, "caustics_reflective", False)
        _set(c, "caustics_refractive", False)
        _set(c, "sample_clamp_indirect", 8.0)
    else:
        _set(c, "max_bounces", 8)
        _set(c, "transparent_max_bounces", 10)
        _set(c, "sample_clamp_indirect", 12.0)
    _set(SCENE.render, "use_persistent_data", True)                 # keep the BVH between frames of the animation
    _set(SCENE.render, "threads_mode", "AUTO")
    HW.update(device="GPU" if used != "CPU" else "CPU", backend=used if used != "CPU" else "", denoiser=den)


def setup_render():
    sc = SCENE
    eng = (PROG.get("engine") or "EEVEE").upper()
    if eng == "CYCLES":
        sc.render.engine = "CYCLES"
        configure_cycles(sc.cycles)
    else:
        for name in ("BLENDER_EEVEE_NEXT", "BLENDER_EEVEE"):
            if _set(sc.render, "engine", name):
                break
        e = sc.eevee
        _set(e, "taa_render_samples", int(PROG.get("samples", 24)))
        _set(e, "taa_samples", 8)
        _set(e, "use_gtao", True)                                   # older EEVEE
        _set(e, "use_shadows", True)                                # EEVEE Next
        _set(e, "use_raytracing", bool(PROG.get("raytrace", False)))
        _set(e, "shadow_ray_count", 2)
        _set(e, "shadow_step_count", 6)
        _set(e, "use_soft_shadows", True)
        _set(e, "use_bloom", False)                                 # bloom is done in the compositor (works in every engine/version)
    r = sc.render
    r.resolution_x, r.resolution_y, r.resolution_percentage = int(PROG["w"]), int(PROG["h"]), 100
    r.fps = int(PROG["fps"])
    r.film_transparent = False
    # --- motion blur (4.2: render setting; older: eevee setting; Cycles: render setting)
    mb = bool(PROG.get("motion_blur", True)) and PROG.get("mode") == "render"
    _set(r, "use_motion_blur", mb)
    _set(r, "motion_blur_shutter", 0.45)
    _set(sc.eevee, "use_motion_blur", mb)
    _set(sc.eevee, "motion_blur_shutter", 0.45)
    # --- cinematic colour management
    vs = sc.view_settings
    for t in ("AgX", "Filmic", "Standard"):
        if _set(vs, "view_transform", t):
            break
    for look in ("AgX - Medium High Contrast", "Medium High Contrast", "None"):
        if _set(vs, "look", look):
            break
    vs.exposure = float(PROG["style"].get("exposure", 0.0))
    # --- bloom / glare in the compositor
    try:
        sc.use_nodes = True
        nt = sc.node_tree
        nt.nodes.clear()
        rl, comp = nt.nodes.new("CompositorNodeRLayers"), nt.nodes.new("CompositorNodeComposite")
        gl = nt.nodes.new("CompositorNodeGlare")
        for kind in ("BLOOM", "FOG_GLOW"):
            if _set(gl, "glare_type", kind):
                break
        _set(gl, "quality", "MEDIUM")
        _set(gl, "threshold", max(1.0, float(PROG["style"].get("bloom_threshold", 0.9))))
        _set(gl, "size", 5)
        _set(gl, "mix", min(-0.7, float(PROG["style"].get("bloom_mix", -0.55))))
        nt.links.new(rl.outputs["Image"], gl.inputs["Image"])
        nt.links.new(gl.outputs["Image"], comp.inputs["Image"])
    except Exception as e:  # noqa: BLE001 - the compositor API changed in Blender 5.x: render without bloom rather than fail
        WARNINGS.append(f"bloom compositor skipped ({type(e).__name__}: {str(e)[:70]})")
    r.image_settings.file_format = "JPEG" if PROG.get("mode") == "render" else "PNG"
    r.image_settings.quality = 96


def setup_world():
    st = PROG["style"]
    w = bpy.data.worlds.new("W")
    SCENE.world = w
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out, bg = nt.nodes.new("ShaderNodeOutputWorld"), nt.nodes.new("ShaderNodeBackground")
    hdri = (PROG.get("assets") or {}).get("hdri")
    strength = float(st.get("world_strength", 1.0))
    if st.get("hide_env_from_camera", False):
        strength = min(strength, 0.25)      # reflection-only HDRI: stronger values bleach every glossy surface to white at grazing angles
    src = None
    if hdri and os.path.exists(hdri):
        tc, mp, env = nt.nodes.new("ShaderNodeTexCoord"), nt.nodes.new("ShaderNodeMapping"), nt.nodes.new("ShaderNodeTexEnvironment")
        env.image = bpy.data.images.load(hdri, check_existing=True)
        _val(mp, "Rotation", (0, 0, math.radians(float(st.get("hdri_rot", 0)))))
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        src = env.outputs["Color"]
    elif st.get("sky") and hasattr(bpy.types, "ShaderNodeTexSky"):
        sk = nt.nodes.new("ShaderNodeTexSky")
        _set(sk, "sky_type", "NISHITA")
        _set(sk, "sun_elevation", math.radians(float(st.get("sun_elev", 38))))
        _set(sk, "sun_rotation", math.radians(float(st.get("sun_rot", 140))))
        src = sk.outputs["Color"]
    if src is None:
        bg.inputs["Color"].default_value = hexc(st.get("bg", "#06121a"))
        bg.inputs["Strength"].default_value = 1.0
        nt.links.new(bg.outputs["Background"], out.inputs["Surface"])
        return
    if st.get("hide_env_from_camera", False):                         # dark studio backdrop, HDRI only in reflections / light
        lp, mx, bgd = nt.nodes.new("ShaderNodeLightPath"), nt.nodes.new("ShaderNodeMix"), nt.nodes.new("ShaderNodeBackground")
        mx.data_type = "RGBA"
        mx.inputs[7].default_value = hexc(st.get("bg", "#06121a"))
        nt.links.new(src, mx.inputs[6])
        nt.links.new(lp.outputs["Is Camera Ray"], mx.inputs["Factor"])
        nt.links.new(mx.outputs[2], bg.inputs["Color"])
    else:
        nt.links.new(src, bg.inputs["Color"])
    bg.inputs["Strength"].default_value = strength
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def setup_stage():
    st = PROG["style"]
    kind = st.get("floor", "studio")
    if kind != "none":
        if kind == "ground":
            m = K.surface(st.get("floor_kind", "soil"), st.get("floor_color"), scale=0.35, rough=0.9)
        else:
            m = K.mat(st.get("floor_color", "#0b1218"), metal=0.0, rough=max(0.45, float(st.get("floor_rough", 0.18))), coat=0.0, micro=0.5, name="floor")
        f = K.plane(14, 14, m, (0, 0, 0), name="FLOOR")
        f["no_detail"] = 1
        K.floor_obj = f
    for spec in st.get("lights", []):
        K.light(spec.get("kind", "AREA"), spec.get("loc", (3, -3, 4)), spec.get("energy", 400), spec.get("color", "#ffffff"), spec.get("size", 3.0), spec.get("target", (0, 0, 0.6)), name="stage")


class Ctx:
    def __init__(self):
        self.t = 0.0
        self.dur = float(PROG["durationSec"])
        self.palette = PROG.get("palette", {})
        self.assets = PROG.get("assets", {})
        self.style = PROG["style"]
        self.anchors = {}
        self.read_tracks = set()
        self.K = K

    def T(self, name):
        self.read_tracks.add(name)
        return track_value((PROG.get("tracks") or {}).get(name), self.t)

    def anchor(self, name, target, offset=(0, 0, 0)):
        e = bpy.data.objects.new("A_" + str(name), None)
        SCENE.collection.objects.link(e)
        e.empty_display_size = 0.02
        if isinstance(target, bpy.types.Object):
            e.parent = target
            e.location = Vector(offset)
        else:
            e.location = Vector(target)
        self.anchors[str(name)] = e
        return e

    def resolve(self, look):
        if isinstance(look, str):
            a = self.anchors.get(look)
            return list((a.matrix_world.translation if a else Vector((0, 0, 0.5)))[:])
        return look


CTX = Ctx()
NS = {}
BAN_CALLS = {"open", "eval", "exec", "compile", "__import__", "input", "globals", "getattr_unsafe"}
OK_IMPORTS = {"math", "mathutils", "bpy", "bmesh", "random"}


def lint(code):
    try:
        tree = ast.parse(code, "<scene>")
    except SyntaxError as e:
        return [f"line {e.lineno}: SyntaxError: {e.msg}"]
    errs = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            for a in n.names:
                if a.name.split(".")[0] not in OK_IMPORTS:
                    errs.append(f"line {n.lineno}: import of '{a.name}' is not allowed (only math, mathutils, bpy, bmesh are; K, Vector, Euler are already given)")
        elif isinstance(n, ast.ImportFrom) and (n.module or "").split(".")[0] not in OK_IMPORTS:
            errs.append(f"line {n.lineno}: import from '{n.module}' is not allowed")
        elif isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in BAN_CALLS:
            errs.append(f"line {n.lineno}: call to {n.func.id}() is not allowed")
        elif isinstance(n, ast.Attribute) and n.attr in ("system", "popen", "urlopen", "remove", "rmtree") and isinstance(n.value, ast.Name) and n.value.id in ("os", "shutil", "subprocess"):
            errs.append(f"line {n.lineno}: {n.value.id}.{n.attr} is not allowed")
        elif isinstance(n, ast.Attribute) and n.attr in ("time",) and isinstance(n.value, ast.Name) and n.value.id == "random":
            errs.append(f"line {n.lineno}: non-deterministic call; use K.rng(seed)")
    if len(SRC_LINES) > MAX_LINES:
        errs.append(f"the code has {len(SRC_LINES)} lines (limit {MAX_LINES}): write a leaner scene")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "build" for n in ast.walk(tree)):
        errs.append("build(ctx) is missing")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "update" for n in ast.walk(tree)):
        errs.append("update(ctx) is missing")
    return errs


SRC_LINES = PROG["code"].splitlines()


def fmt_exc(prefix):
    tb = traceback.extract_tb(sys.exc_info()[2])
    fr = [f for f in tb if f.filename == "<scene>"]
    et, ev = sys.exc_info()[0].__name__, str(sys.exc_info()[1])[:300]
    if fr:
        ln = fr[-1].lineno
        src = SRC_LINES[ln - 1].strip() if 0 < ln <= len(SRC_LINES) else ""
        return f"{prefix} line {ln} `{src[:110]}`: {et}: {ev}"
    return f"{prefix}: {et}: {ev}"


def apply_pose(t):
    CTX.t = t
    NS["update"](CTX)
    cam_pose(t)
    bpy.context.view_layer.update()


CAM = None
CAM_PREV_Q = None


def make_camera():
    global CAM
    cd = bpy.data.cameras.new("Cam")
    cd.sensor_fit = "VERTICAL"
    cd.clip_start, cd.clip_end = 0.01, 400
    CAM = bpy.data.objects.new("Cam", cd)
    SCENE.collection.objects.link(CAM)
    CAM.rotation_mode = "QUATERNION"
    SCENE.camera = CAM
    st = PROG["style"]
    cd.dof.use_dof = bool(st.get("dof", True))
    cd.dof.aperture_fstop = float(st.get("fstop", 2.4))
    _set(cd.dof, "aperture_blades", 6)


def cam_pose(t):
    global CAM_PREV_Q
    pos, look, dist, fov, roll = camera_at(PROG["camera"], t, CTX.resolve)
    pos, look, fov, hit = rig_apply(t, pos, look, fov, RIG)        # cinema moves on top of the director's plan (dolly zoom, truck, impacts)
    dist = max(0.05, (Vector(pos) - Vector(look)).length)
    amp = (float(RIG["shake"]) if RIG.get("shake") is not None else float(PROG["style"].get("shake", 0.0035))) * min(1.0, dist / 2.0 + 0.2)
    sx, sy, sz = shake(t, amp)
    sx, sy, sz = sx + hit[0], sy + hit[1], sz + hit[2]
    pos = [pos[0] + sx, pos[1] + sy, pos[2] + sz]
    look = [look[0] + sx * 0.5, look[1] + sy * 0.5, look[2] + sz * 0.5]
    CAM.location = Vector(pos)
    d = Vector(look) - Vector(pos)
    q = d.to_track_quat("-Z", "Y")
    if roll:
        q = q @ Quaternion((0, 0, 1), math.radians(roll))
    if CAM_PREV_Q is not None and q.dot(CAM_PREV_Q) < 0:
        q.negate()
    CAM_PREV_Q = q.copy()
    CAM.rotation_quaternion = q
    CAM.data.angle = math.radians(max(12.0, min(80.0, fov)))
    CAM.data.dof.focus_distance = rig_focus_distance(t, RIG.get("focus_keys"), float(RIG.get("rack", 0.6)), pos, CTX.resolve, max(0.05, dist))
    if RIG.get("fstop"):
        CAM.data.dof.aperture_fstop = float(RIG["fstop"])


def screen_of(name):
    e = CTX.anchors.get(name)
    if e is None:
        return None
    p = e.matrix_world.translation
    v = world_to_camera_view(SCENE, CAM, p)
    ok = 0.02 < v.x < 0.98 and 0.04 < v.y < 0.96 and v.z > 0
    return [round(float(v.x), 4), round(1.0 - float(v.y), 4), 1 if ok else 0]


def cleanup_memory():
    """Drop everything nothing uses any more (removed default lights, replaced materials, orphan meshes / images) and collect garbage:
    scenes of up to 2500 objects / 2.5 M triangles must leave room for the render itself."""
    try:
        for coll in (bpy.data.meshes, bpy.data.curves, bpy.data.materials, bpy.data.lights, bpy.data.images, bpy.data.textures, bpy.data.node_groups):
            for blk in list(coll):
                if blk.users == 0:
                    coll.remove(blk)
    except Exception:  # noqa: BLE001 - cleanup is best effort
        pass
    gc.collect()


def mesh_stats():
    tris = objs = 0
    for o in SCENE.objects:
        if o.type == "MESH":
            objs += 1
            tris += sum(max(1, len(p.vertices) - 2) for p in o.data.polygons)
    return objs, tris


def write_report(extra):
    rep = {"ok": not ERRORS, "errors": ERRORS[:10], "warnings": WARNINGS[:12], "engine": SCENE.render.engine, "blender": bpy.app.version_string, "seconds": round(time.time() - T0, 1),
           "hardware": dict(HW)}
    rep.update(extra)
    json.dump(rep, open(REPORT, "w", encoding="utf-8"), ensure_ascii=False)


def main():
    mode = PROG["mode"]
    setup_render()
    setup_world()
    setup_stage()
    make_camera()
    errs = lint(PROG["code"])
    if errs:
        ERRORS.extend(errs)
        return write_report({})
    NS.update({"bpy": bpy, "math": math, "K": K, "Vector": Vector, "Euler": Euler, "Matrix": Matrix, "Quaternion": Quaternion, "bmesh": bmesh, "__builtins__": __builtins__})
    try:
        exec(compile(PROG["code"], "<scene>", "exec"), NS)
        NS["build"](CTX)
    except Exception:  # noqa: BLE001
        ERRORS.append(fmt_exc("build()"))
        return write_report({})
    for need in PROG.get("requiredAnchors", []):
        if need not in CTX.anchors:
            ERRORS.append(f"anchor '{need}' was never registered: call ctx.anchor('{need}', <object>, [dx,dy,dz]) in build() on the real part it means")
    det = K.enforce_detail()
    bpy.context.view_layer.update()
    cleanup_memory()
    objs, tris = mesh_stats()
    if objs < 3:
        ERRORS.append(f"the scene has only {objs} mesh object(s): build the hero object from many parts (layers, screws, ribs, traces)")
    if objs > MAX_OBJECTS or tris > MAX_TRIS:
        ERRORS.append(f"too heavy ({objs} objects, {tris} triangles): use linked duplicates (K.scatter), fewer segments; limits {MAX_OBJECTS} objects / {MAX_TRIS / 1e6:.1f}M triangles")
        cleanup_memory()
    # ---- probe poses: errors in update(), NaN, anchors on screen when their callouts are shown
    times = [float(x) for x in PROG.get("times", [])] or [PROG["durationSec"] * 0.5]
    screen, offscreen = {}, []
    try:
        for t in times:
            apply_pose(t)
            for n, e in CTX.anchors.items():
                p = e.matrix_world.translation
                if not all(math.isfinite(c) for c in p):
                    ERRORS.append(f"anchor '{n}' has a NaN position at t={t:.1f}s (check divisions / sqrt in update)")
        for c in PROG.get("callouts", []):
            apply_pose((c["from"] + c["to"]) / 2)
            s = screen_of(c["anchor"])
            if s is None:
                continue
            if not s[2]:
                offscreen.append({"id": c["id"], "anchor": c["anchor"], "at": s})
    except Exception:  # noqa: BLE001
        ERRORS.append(fmt_exc("update()"))
        return write_report({"detail": det})
    for tr in PROG.get("requiredTracks", []):
        if tr not in CTX.read_tracks:
            WARNINGS.append(f"track '{tr}' is never read with ctx.T('{tr}') in update(): the director's timing has no effect on the picture")
    if det["bevel"] + 0 == 0 and det["meshes"] > 6:
        WARNINGS.append("no bevels were added (all meshes already had one)")
    if ERRORS:
        return write_report({"detail": det, "stats": {"objects": objs, "tris": tris}})
    if mode == "probe":
        stills, rtimes = [], []
        for k, t in enumerate(times):
            apply_pose(t)
            p = os.path.join(PROG["out_dir"], f"still_{k}.png")
            SCENE.render.filepath = p
            t1 = time.time()
            try:
                bpy.ops.render.render(write_still=True)
            except Exception:  # noqa: BLE001
                ERRORS.append(fmt_exc("render"))
                break
            rtimes.append(round(time.time() - t1, 2))
            if os.path.exists(p):
                stills.append(p)
            row = {n: screen_of(n) for n in CTX.anchors}
            screen[str(k)] = row
        return write_report({"detail": det, "stats": {"objects": objs, "tris": tris}, "stills": stills, "screen": screen, "offscreen": offscreen, "times": times, "frame_s": rtimes})
    # ------------------------------------------------------------------ render mode: bake -> keyframes
    fps, dur = int(PROG["fps"]), float(PROG["durationSec"])
    n = max(2, int(math.ceil(dur * fps)))
    tracked = [o for o in SCENE.objects if o.type in ("MESH", "EMPTY", "CURVE", "FONT", "LIGHT") and o is not CAM and not o.name.startswith("A_")]
    last, lastkey = {}, {}
    path = {nme: [] for nme in {c["anchor"] for c in PROG.get("callouts", [])}}
    try:
        for f in range(n):
            apply_pose(min(dur, f / fps))
            SCENE.frame_set(f)
            for o in tracked:
                cur = tuple(o.location) + tuple(o.rotation_euler) + tuple(o.scale)
                if f == 0 or cur != last.get(o.name):
                    if f > 0 and lastkey.get(o.name, f) < f - 1 and o.name in last:   # hold the old pose until just before the change
                        pl, pr, ps = last[o.name][:3], last[o.name][3:6], last[o.name][6:]
                        cl, cr, cs = tuple(o.location), tuple(o.rotation_euler), tuple(o.scale)
                        o.location, o.rotation_euler, o.scale = pl, pr, ps
                        for dp in ("location", "rotation_euler", "scale"):
                            o.keyframe_insert(dp, frame=f - 1)
                        o.location, o.rotation_euler, o.scale = cl, cr, cs
                    for dp in ("location", "rotation_euler", "scale"):
                        o.keyframe_insert(dp, frame=f)
                    last[o.name], lastkey[o.name] = cur, f
            CAM.keyframe_insert("location", frame=f)
            CAM.keyframe_insert("rotation_quaternion", frame=f)
            CAM.data.keyframe_insert("lens", frame=f)   # "angle" is derived from lens and cannot be keyframed (Blender 4.x)
            CAM.data.dof.keyframe_insert("focus_distance", frame=f)
            for nme in path:
                path[nme].append(screen_of(nme))
    except Exception:  # noqa: BLE001
        ERRORS.append(fmt_exc("update() while baking"))
        return write_report({"detail": det})
    SCENE.frame_start, SCENE.frame_end = 0, n - 1
    SCENE.render.filepath = os.path.join(PROG["out_dir"], "f_")
    cleanup_memory()
    done = {"n": 0}

    def _post(*_a):
        done["n"] += 1
        if done["n"] % 10 == 0:
            print(f"[blender] frame {done['n']}/{n} {time.time() - T0:.0f}s", flush=True)
    bpy.app.handlers.render_post.append(_post)
    try:
        bpy.ops.render.render(animation=True)
    except Exception:  # noqa: BLE001
        ERRORS.append(fmt_exc("render"))
    write_report({"detail": det, "stats": {"objects": objs, "tris": tris}, "frames": done["n"], "expected": n, "fps": fps, "screen_path": path})


try:
    main()
except SystemExit:
    raise
except Exception:  # noqa: BLE001
    ERRORS.append("runner: " + traceback.format_exc()[-600:])
    write_report({})
