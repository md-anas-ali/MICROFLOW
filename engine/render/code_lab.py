"""Pure helpers of the Blender code generator: extract / lint model code, render budget, critic parsing, safe fallback scene."""
from __future__ import annotations

import ast
import json
import re

FPS_STEPS = (30, 24, 20, 15, 12, 10, 8, 6)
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
    if len(code) > 26000:
        errs.append(f"the code is too long ({len(code)} chars, limit 26000): write a leaner scene")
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

def build(ctx):
    P = ctx.palette
    acc = P.get('accent', '#38bdf8')
    root = K.group('root', (0, 0, 0.35)); S['root'] = root; S['layers'] = []
    cols = ['#1d2733', '#243447', '#1f3b3a', '#2b2f45', '#33261f']
    n = max(3, min(6, len(NAMES) + 1))
    for i in range(n):
        top = (i == n - 1)
        mat = K.mat(cols[i % len(cols)], metal=0.7, rough=0.32, coat=0.5, lines=top, emit=acc)
        slab = K.box(2.4 - 0.08 * i, 1.6, 0.1, mat, (0, 0, i * 0.16), name='layer%d' % i, bevel=0.014, parent=root)
        K.screws(slab, 4)
        if i == n - 2:
            K.circuit(slab, 2.2 - 0.08 * i, 1.4, 0.05, seed=i + 3)
        K.box(2.41 - 0.08 * i, 1.61, 0.012, K.glow(acc, 2.4), (0, 0, -0.045), name='edge', parent=slab)
        S['layers'].append(slab)
    for k, nm in enumerate(NAMES):
        ctx.anchor(nm, S['layers'][k % n], [0.5 * ((k % 3) - 1), 0.25 * (1 if k % 2 else -1), 0.06])
    S['flow'] = K.flow([[-1.0, 0.5, 0.9], [-0.2, 0.2, 0.5], [0.5, 0.4, 0.2], [1.0, 0.3, 0.7]], count=60, color=acc)

def update(ctx):
    p = ctx.T(TRACKS[0]) if TRACKS else K.smooth(ctx.dur * 0.25, ctx.dur * 0.6, ctx.t)
    for tr in TRACKS[1:]:
        ctx.T(tr)
    K.explode(S['layers'], gap=0.45, p=p)
    S['root'].rotation_euler.z = math.sin(ctx.t * 0.35) * 0.12
    S['flow'].update(ctx.t)
'''


def fallback_code(d: dict | None) -> str:
    d = d or {}
    return FALLBACK_PY.replace("__ANCHORS__", json.dumps(d.get("requiredAnchors") or ["core"])).replace("__TRACKS__", json.dumps(d.get("requiredTracks") or []))
