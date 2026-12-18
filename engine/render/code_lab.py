"""Pure helpers of the Blender code generator: extract / lint model code (up to 350 lines), render budget, critic parsing, and a cinematic fallback scene
(X-ray shell, glowing core, exploded discs, flowing particles) so even a failed AI scene looks designed, not like generic primitives."""
from __future__ import annotations

import ast
import json
import re

FPS_STEPS = (30, 24, 20, 15, 12, 10, 8, 6)
# generated-scene limits (relaxed for the cinema-grade engine; blender_scene.py enforces the same numbers inside Blender)
MAX_LINES, MAX_CHARS = 350, 42000
MAX_OBJECTS, MAX_TRIS = 2500, 2_500_000
HARD = {"dark", "missing_subject", "cut_off", "blown_out"}


def extract_py(raw: str) -> str:
    t = str(raw or "").strip()
    m = re.findall(r"```(?:python|py)?\s*\n(.*?)```", t, re.S | re.I)
    t = max(m, key=len) if m else re.sub(r"^```(?:python|py)?\s*|\s*```$", "", t)
    return t.strip()


def py_lint(code: str) -> list[str]:
    """Fast syntax / contract check in plain Python (no Blender start needed). The real sandbox lint runs inside Blender again."""
    errs = []
    if len(code) < 150:
        errs.append("the answer contains no scene code (expected one ```python block defining build(ctx) and update(ctx))")
        return errs
    if len(code.splitlines()) > MAX_LINES:
        errs.append(f"the code has {len(code.splitlines())} lines (limit {MAX_LINES}): write a leaner scene")
    if len(code) > MAX_CHARS:
        errs.append(f"the code is too long ({len(code)} chars, limit {MAX_CHARS}): write a leaner scene")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"line {e.lineno}: SyntaxError: {e.msg}"]
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for need in ("build", "update"):
        if need not in names:
            errs.append(f"def {need}(ctx) is missing")
    return errs


def even(x: float) -> int:
    return int(round(x / 2.0)) * 2


def plan_render(frame_s: float | None, probe_px: int, probe_samples: int, durs: list[float], budget_s: float, w0: int, samples: int) -> dict:
    """Pick (width, height, render fps, samples) so that the whole render fits the budget. frame_s = seconds per test still at the probe size."""
    total = sum(durs) or 1.0
    pf = frame_s if frame_s and frame_s > 0 else 20.0
    w = w0
    while True:
        h = even(w * 16 / 9)
        cost = max(0.25, pf * (w * h) / probe_px * (samples / max(1, probe_samples)) ** 0.5)
        for fps in FPS_STEPS:
            if total * fps * cost <= budget_s:
                return {"w": even(w), "h": h, "fps": fps, "samples": samples, "cost_s": round(cost, 2), "est_min": round(total * fps * cost / 60, 1), "fits": True}
        if w <= 360:
            fps = FPS_STEPS[-1]
            return {"w": even(w), "h": h, "fps": fps, "samples": max(6, samples // 2), "cost_s": round(cost, 2), "est_min": round(total * fps * cost / 60, 1), "fits": False}
        w = int(w * 0.8)


def critic_validator(o) -> dict:
    if not isinstance(o, dict):
        raise ValueError("not an object")
    probs = []
    for p in (o.get("problems") or [])[:4]:
        if isinstance(p, dict) and p.get("detail"):
            probs.append({"type": str(p.get("type") or "other")[:20], "detail": str(p["detail"])[:140], "fix": str(p.get("fix") or "")[:200]})
    try:
        score = max(0, min(10, int(float(o.get("score", 5)))))
    except (TypeError, ValueError):
        score = 5
    ok = bool(o.get("ok")) and score >= 7 and not any(p["type"] in HARD for p in probs)
    return {"ok": ok, "score": score, "problems": probs}


def fmt_problems(items: list[str], critic: dict | None) -> str:
    lines = [f"- {x}" for x in items]
    if critic:
        lines += [f"- [{p['type']}] {p['detail']}" + (f"  -> FIX: {p['fix']}" if p["fix"] else "") for p in critic["problems"]]
    return "\n".join(lines)[:2400]


FALLBACK_PY = r'''
NAMES = __ANCHORS__
TRACKS = __TRACKS__
S = {}

def _try(fn, *a, **k):
    # the cinema helpers are optional polish: a failure there must never sink the fallback scene
    try:
        return fn(*a, **k)
    except Exception:
        return None

def build(ctx):
    P = ctx.palette
    acc, acc2 = P.get('accent', '#22d3ee'), P.get('accent2', '#facc15')
    _try(K.studio_light, target=(0, 0, 0.9), key=1.0, fill=0.4, rim=1.2, hdri=0.5)
    _try(K.cam_rig, shake=0.003)      # the pipeline adds the dolly-zoom hook to scene 1 only
    root = K.group('root', (0, 0, 0.1)); S['root'] = root
    root.scale = (0.72, 0.72, 0.72)       # keeps the exploded stack inside a 9:16 frame at the director's default distance
    # --- base plate: machined slab with screws, a micro-circuit and a glowing edge
    base = K.box(3.0, 2.4, 0.12, K.mat('#141b24', metal=0.85, rough=0.3, coat=0.3, lines=True, emit=acc), (0, 0, 0), name='base', bevel=0.02, parent=root)
    K.screws(base, 4)
    K.circuit(base, 2.7, 2.1, 0.06, seed=7, density=1.1)
    K.box(3.02, 2.42, 0.014, K.glow(acc, 2.6), (0, 0, -0.06), name='edge', parent=base)
    # --- stacked discs (explode apart): each one a different engineered material
    cols = ['#1d2733', '#27415a', '#1f4a44', '#3a2f55', '#4a3326', '#243447']
    n = max(4, min(6, len(NAMES) + 2))
    S['layers'] = []
    for i in range(n):
        mat = K.mat(cols[i % len(cols)], metal=0.8, rough=0.32, coat=0.3, lines=(i % 2 == 0), emit=acc)
        d = K.cyl(0.95 - 0.04 * i, 0.07, mat, (0, 0, 0.35 + i * 0.2), name='disc%d' % i, bevel=0.012, parent=root)
        K.torus(0.95 - 0.04 * i, 0.012, K.glow(acc if i % 2 else acc2, 3.0), (0, 0, 0.0), name='rim%d' % i, parent=d, seg=64, rseg=8)
        for k in range(8):
            K.box(0.06, 0.06, 0.02, K.glow(acc2, 4.0), (0.6 * math.cos(k * 0.785), 0.6 * math.sin(k * 0.785), 0.045), name='led', parent=d)
        S['layers'].append(d)
    # --- glowing core with orbiting rings (the thing the viewer should look at)
    S['core_mat'] = K.glow(acc2, 5.0)
    core = K.sphere(0.26, S['core_mat'], (0, 0, 0.35 + n * 0.1), name='core', parent=root)
    S['rings'] = [K.torus(0.42 + 0.12 * j, 0.012, K.glow(acc, 3.0), (0, 0, 0.35 + n * 0.1), (70 * j, 25 * j, 0), name='ring%d' % j, parent=root) for j in range(3)]
    # --- X-ray shell + ribs: translucent, glowing silhouette, sliced open to show the inside
    S['xmat'] = _try(K.xray, None, color=acc, opacity=0.1, rim=2.8)
    shell = K.cyl(1.18, 1.75, S['xmat'] or K.glass(acc, 0.12), (0, 0, 0.35 + n * 0.1), name='shell', parent=root, seg=64)
    _try(K.cutaway, shell, 'y', -0.05, False)
    rib = K.mat('#9aa7b5', metal=1.0, rough=0.28)
    for k in range(7):                      # ribs only on the far half: the near half is sliced away so the inside stays visible
        a = k * 0.5236
        K.box(0.035, 0.035, 1.7, rib, (1.2 * math.cos(a), 1.2 * math.sin(a), 0.35 + n * 0.1), name='rib', parent=root, bevel=0.008)
    # --- pipes with flowing particles + micro cells floating inside the shell
    pts = [[-1.0, -0.4, 0.5], [-0.7, 0.0, 0.9], [-0.2, 0.2, 0.55 + n * 0.1], [0.2, 0.05, 0.9 + n * 0.1]]
    K.tube(pts, 0.035, K.mat('#2a3340', metal=0.9, rough=0.3), name='pipe', parent=root)
    S['flow'] = K.flow(pts, count=70, color=acc, speed=0.22, size=0.022)
    S['flow2'] = K.flow([[1.0, 0.4, 0.45], [0.6, 0.0, 0.8], [0.2, -0.1, 0.6 + n * 0.1]], count=50, color=acc2, speed=0.3, size=0.018, seed=5)
    cell = K.sphere(0.035, K.glow(acc2, 2.2), (0, 0, -9), name='cell_proto', seg=12)
    K.scatter(cell, 90, area=(-0.8, -0.8, 0.8, 0.8), seed=4, scale=(0.5, 1.3), z=0.5 + n * 0.1)
    for k, nm in enumerate(NAMES):
        ctx.anchor(nm, S['layers'][k % n], [0.3 * ((k % 3) - 1), 0.2 * (1 if k % 2 else -1), 0.06])
    _try(K.focus, NAMES[0] if NAMES else None, 2.0)

def update(ctx):
    vals = [ctx.T(tr) for tr in TRACKS]
    p = vals[0] if vals else K.smooth(ctx.dur * 0.25, ctx.dur * 0.6, ctx.t)
    K.explode(S['layers'], gap=0.42, p=p)
    xr = vals[1] if len(vals) > 1 else K.smooth(ctx.dur * 0.15, ctx.dur * 0.45, ctx.t)
    if S.get('xmat'):
        K.xray_fade(S['xmat'], xr)
    for j, r in enumerate(S['rings']):
        r.rotation_euler.z = ctx.t * (0.9 + 0.5 * j)
    _try(K.emit, S['core_mat'], 4.0 + 3.0 * K.pulse(ctx.t, 1.1))
    S['root'].rotation_euler.z = math.sin(ctx.t * 0.35) * 0.14
    S['flow'].update(ctx.t)
    S['flow2'].update(ctx.t)
'''


def fallback_code(d: dict | None) -> str:
    d = d or {}
    return FALLBACK_PY.replace("__ANCHORS__", json.dumps(d.get("requiredAnchors") or ["core"])).replace("__TRACKS__", json.dumps(d.get("requiredTracks") or []))
