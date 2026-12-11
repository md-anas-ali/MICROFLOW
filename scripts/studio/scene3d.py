"""Zero-asset 3D explainer: the contract between the AI (director JSON + Three.js code) and the renderer.

  extract_code      pulls the JavaScript out of a model answer
  normalize_directives   camera path / tracks / callouts / counters from the director, checked and converted to SECONDS
  node_check        runs video_engine/scene3d_check.mjs (real three.js in Node, no browser): the error text goes back to the model
  fallback_code     a scene written by CODE (layered, glowing, exploded view) so that a scene never breaks the video
Nothing here is artwork: no image, no model, no stock library.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .common import env, env_int, log, truthy

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "video_engine"
NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
BN_RE = re.compile(r"[\u0980-\u09FF]")
EASES = ("linear", "in", "out", "inOut", "soft", "back")
MAX_CODE = 24000


class SceneCodeError(ValueError):
    """Raised for an answer that cannot be a scene (the Finder treats ValueError as 'unusable answer')."""


# --------------------------------------------------------------------- code ----
def extract_code(raw: str) -> str:
    t = str(raw or "").strip()
    m = re.findall(r"```(?:javascript|js|typescript|ts)?\s*\n(.*?)```", t, re.S | re.I)
    if m:
        t = max(m, key=len)
    else:
        t = re.sub(r"^```(?:javascript|js)?\s*|\s*```$", "", t)            # unterminated fence (truncated answer)
    t = t.strip()
    t = re.sub(r"^\s*export\s+default\s+", "", t, flags=re.M)               # models like to add this
    t = re.sub(r"^\s*(?:import|export)\s.*?;?\s*$", "", t, flags=re.M)       # stray import lines (THREE and K are given)
    return t.strip()


def quick_lint(code: str) -> list[str]:
    """Cheap checks before the Node run (the Node run does the real linting)."""
    out = []
    if len(code) < 120:
        out.append("the answer contains no scene code (expected a ```js block defining build(ctx) and update(ctx))")
    if len(code) > MAX_CODE:
        out.append(f"the code is too long ({len(code)} characters, limit {MAX_CODE}): write a leaner scene")
    if code and not re.search(r"\bbuild\b", code):
        out.append("build(ctx) is missing")
    if code and not re.search(r"\bupdate\b", code):
        out.append("update(ctx) is missing")
    return out


# ------------------------------------------------------------------- timing ----
def resolve_at(at, words: list[dict], dur: float, default: float | None = None) -> float | None:
    """A moment in the scene: word index (int / '3'), a Bangla substring of a word, or a fraction 0..1 (float). -> seconds."""
    if at is None or at == "":
        return default
    n = len(words)
    try:
        if isinstance(at, bool):
            return default
        if isinstance(at, int) or (isinstance(at, str) and re.fullmatch(r"\d+", at.strip())):
            i = max(0, min(n - 1, int(at)))
            return float(words[i]["start"]) if n else min(dur, int(at) * 0.4)
        if isinstance(at, float) or (isinstance(at, str) and re.fullmatch(r"\d*\.\d+", at.strip())):
            return max(0.0, min(dur - 0.05, float(at) * dur))
    except (ValueError, KeyError):
        return default
    s = str(at).strip()
    for w in words:
        if s and s in str(w.get("w", "")):
            return float(w["start"])
    return default


def _num(v, lo, hi, d):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return d
    return d if x != x else max(lo, min(hi, x))


def _name(v) -> str | None:
    s = str(v or "").strip().lower().replace("-", "_").replace(" ", "_")
    return s if NAME_RE.match(s) else None


def default_camera(dur: float, look="origin") -> list[dict]:
    look = [0, 0.3, 0] if look == "origin" else look
    return [{"t": 0.0, "look": look, "dist": 4.6, "az": 28, "el": 20, "fov": 35, "e": "inOut"},
            {"t": round(dur, 3), "look": look, "dist": 3.3, "az": -18, "el": 16, "fov": 35, "e": "inOut"}]


def normalize_directives(raw: dict, words: list[dict], dur: float) -> dict:
    """Director JSON -> {camera, tracks, callouts, counters, requiredAnchors, requiredTracks} with every time in seconds."""
    if not isinstance(raw, dict):
        raise ValueError("the director answer is not an object")
    # ---- camera
    cam = []
    for k in (raw.get("camera") or [])[:8]:
        if not isinstance(k, dict):
            continue
        t = resolve_at(k.get("at"), words, dur, None)
        look = k.get("look")
        if isinstance(look, list) and len(look) == 3 and all(isinstance(x, (int, float)) for x in look):
            look = [max(-50, min(50, float(x))) for x in look]
        else:
            look = _name(look)
        if t is None or look is None:
            continue
        cam.append({"t": round(t, 3), "look": look, "dist": round(_num(k.get("dist"), 0.05, 40, 4.0), 3), "az": round(_num(k.get("az"), -720, 720, 20), 2),
                    "el": round(_num(k.get("el"), -80, 88, 15), 2), "fov": round(_num(k.get("fov"), 18, 70, 35), 1),
                    "roll": round(_num(k.get("roll"), -30, 30, 0), 1), "e": k.get("e") if k.get("e") in EASES else "inOut"})
    cam.sort(key=lambda c: c["t"])
    for a, b in zip(cam, cam[1:]):
        if b["t"] - a["t"] < 0.15:
            b["t"] = round(a["t"] + 0.15, 3)
    if not cam:
        first_look = next((_name(c.get("anchor")) for c in raw.get("callouts") or [] if isinstance(c, dict) and _name(c.get("anchor"))), None)
        cam = default_camera(dur, first_look or "origin")
    if cam[0]["t"] > 0.05:
        cam.insert(0, {**cam[0], "t": 0.0})
    if len(cam) < 2:
        cam.append({**cam[-1], "t": round(dur, 3), "dist": round(cam[-1]["dist"] * 0.82, 3), "az": cam[-1]["az"] + 14})
    # ---- tracks (animation progress curves the code reads with ctx.T(name))
    tracks: dict[str, list[dict]] = {}
    for name, keys in list((raw.get("tracks") or {}).items())[:5] if isinstance(raw.get("tracks"), dict) else []:
        nm = _name(name)
        if not nm or not isinstance(keys, list):
            continue
        ks = []
        for k in keys[:8]:
            if not isinstance(k, dict):
                continue
            t = resolve_at(k.get("at"), words, dur, None)
            if t is not None:
                ks.append({"t": round(t, 3), "v": round(_num(k.get("v"), -10, 10, 0), 4), "e": k.get("e") if k.get("e") in EASES else "inOut"})
        ks.sort(key=lambda x: x["t"])
        if len(ks) == 1:
            ks = [{"t": 0.0, "v": 0.0, "e": "inOut"}, ks[0]]
        if ks:
            tracks[nm] = ks
    # ---- callouts (Bangla label + leader line to a 3D anchor)
    callouts, sides = [], ["right", "left"]
    for c in (raw.get("callouts") or [])[:4]:
        if not isinstance(c, dict):
            continue
        a, title = _name(c.get("anchor")), str(c.get("title") or "").strip()[:30]
        sub = str(c.get("sub") or "").strip()[:44]
        t0 = resolve_at(c.get("from"), words, dur, None)
        if not a or not title or t0 is None or not (BN_RE.search(title) or BN_RE.search(sub)):
            continue
        t1 = resolve_at(c.get("to"), words, dur, None)
        t1 = min(dur, max(t0 + 1.4, t1 if t1 is not None else t0 + 2.8))
        n = c.get("n")
        callouts.append({"id": f"c{len(callouts) + 1}", "anchor": a, "title": title, "sub": sub, "n": int(n) if isinstance(n, (int, float)) and 1 <= n <= 9 else None,
                         "from": round(t0, 3), "to": round(t1, 3), "side": c.get("side") if c.get("side") in sides else sides[len(callouts) % 2]})
    for i, c in enumerate(callouts):                                       # callouts that are on screen together use opposite sides
        for d in callouts[:i]:
            if c["from"] < d["to"] and d["from"] < c["to"] and c["side"] == d["side"]:
                c["side"] = "left" if d["side"] == "right" else "right"
    # ---- counters (big numbers / years)
    counters = []
    for c in (raw.get("counters") or [])[:2]:
        if not isinstance(c, dict):
            continue
        t0 = resolve_at(c.get("from"), words, dur, None)
        val, txt = c.get("value"), str(c.get("text") or "").strip()[:24]
        if t0 is None or not (isinstance(val, (int, float)) and not isinstance(val, bool) and val >= 0 or txt):
            continue
        t1 = resolve_at(c.get("to"), words, dur, None)
        t1 = min(dur, max(t0 + 1.5, t1 if t1 is not None else t0 + 3.0))
        counters.append({"id": f"n{len(counters) + 1}", "value": float(val) if isinstance(val, (int, float)) and not isinstance(val, bool) else None, "text": txt or None,
                         "count": bool(c.get("count", isinstance(val, (int, float)))), "label": str(c.get("label") or "")[:26], "sub": str(c.get("sub") or "")[:40],
                         "from": round(t0, 3), "to": round(t1, 3), "y": round(_num(c.get("y"), 0.1, 0.5, 0.16), 3)})
    # ---- what the code must provide
    anchors = []
    for x in [c["anchor"] for c in callouts] + [k["look"] for k in cam if isinstance(k["look"], str)] + [_name(a) for a in (raw.get("anchors") or [])[:8]]:
        if x and x not in anchors:
            anchors.append(x)
    return {"camera": cam, "tracks": tracks, "callouts": callouts, "counters": counters, "requiredAnchors": anchors, "requiredTracks": list(tracks)}


# ----------------------------------------------------------------- node check ----
def node_check(program: dict, work: Path, name: str = "check", timeout: int | None = None) -> dict:
    """Dry-run the scene in Node with the real three.js. {'ok': bool, 'errors': [...], 'warnings': [...], 'offscreen': [...], 'stats': {...}}.
    If Node itself cannot run the check, the scene is NOT rejected for that (the browser stills still test it)."""
    pf = work / f"{name}.json"
    pf.write_text(json.dumps(program, ensure_ascii=False), encoding="utf-8")
    cmd = ["node", str(ENGINE / "scene3d_check.mjs"), "--program", str(pf)] + (["--stub"] if truthy("STUDIO_3D_STUB") else [])
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout or env_int("STUDIO_3D_CHECK_TIMEOUT", 90), cwd=str(ENGINE))
        line = [ln for ln in (r.stdout or "").splitlines() if ln.strip().startswith("{")]
        res = json.loads(line[-1])
        res.setdefault("errors", []); res.setdefault("warnings", []); res.setdefault("offscreen", [])
        return res
    except Exception as e:  # noqa: BLE001 - a broken checker must never break the video
        log("3d", f"dry-run could not run ({type(e).__name__}: {str(e)[:120]}); the browser stills will test the scene")
        return {"ok": True, "skipped": str(e)[:160], "errors": [], "warnings": [], "offscreen": [], "stats": {}}


def format_errors(res: dict) -> str:
    return "\n".join(f"- {e}" for e in res.get("errors", [])[:8])[:1800]


def fix_offscreen_camera(directives: dict, offscreen: list[dict]) -> bool:
    """A callout points at an anchor that is outside the frame while it is shown: the director's camera is corrected by code
    (a key that looks at that anchor is inserted just before the callout appears). Returns True if something changed."""
    cam, changed = directives["camera"], False
    for o in offscreen:
        c = next((x for x in directives["callouts"] if x["id"] == o["id"]), None)
        if not c:
            continue
        before = [k for k in cam if k["t"] <= c["from"]] or [cam[0]]
        ref = before[-1]
        if ref["look"] == c["anchor"]:
            ref["dist"] = round(ref["dist"] * 1.35, 3)                  # already looking there: it is too close, back off
            changed = True
            continue
        t = max(0.0, round(c["from"] - 0.5, 3))
        if any(abs(k["t"] - t) < 0.12 for k in cam):
            for k in cam:
                if abs(k["t"] - t) < 0.12:
                    k["look"] = c["anchor"]
        else:
            cam.append({**ref, "t": t, "look": c["anchor"], "dist": max(ref["dist"], 1.2)})
        changed = True
    cam.sort(key=lambda k: k["t"])
    return changed


# --------------------------------------------------------------- fallback scene ----
FALLBACK = r"""
// Written by CODE (not by a model): a layered, glowing, exploded object. Used only when the model could not produce a working scene.
const NAMES = __ANCHORS__;
const TRACKS = __TRACKS__;
function build(ctx) {
  K.studio(ctx.scene, { rim: ctx.palette.accent || '#38bdf8' });
  const g = new THREE.Group(); ctx.scene.add(g);
  const cols = ['#1d2733', '#243447', '#1f3b3a', '#2b2f45', '#33261f'];
  const layers = Math.max(3, Math.min(7, NAMES.length + 1));
  for (let i = 0; i < layers; i++) {
    const top = i === layers - 1, w = 1.8 - 0.06 * i;
    const mat = K.mat({ color: top ? '#202c38' : cols[i % cols.length], metal: 0.65, rough: 0.32, clearcoat: 0.5, map: top ? K.circuitTex(i + 3) : null });
    const slab = K.mesh(K.slab(w, 0.1, 1.2, 0.05), mat, { pos: [0, i * 0.13, 0], name: 'layer' + i });
    slab.add(K.mesh(K.slab(w + 0.012, 0.014, 1.212, 0.02), K.glow(i % 2 ? (ctx.palette.accent2 || '#fb923c') : (ctx.palette.accent || '#38bdf8'), 2.4), { pos: [0, -0.035, 0], cast: false }));
    g.add(slab);
  }
  NAMES.forEach((n, i) => ctx.anchor(n, g.children[i % layers], [0.4 * ((i % 3) - 1), 0.07, 0.28 * (i % 2 ? 1 : -1)]));
  const flow = K.flow([[-0.85, 0.06, 0.35], [-0.25, 0.3, 0.1], [0.4, 0.5, -0.2], [0.9, 0.75, 0.05]], { count: 70, color: ctx.palette.accent || '#7dd3fc', speed: 0.22 });
  ctx.scene.add(flow.object);
  ctx.scene.userData.fb = { g, flow, layers };
}
function update(ctx) {
  const { g, flow } = ctx.scene.userData.fb;
  const p = TRACKS.length ? ctx.T(TRACKS[0]) : K.smooth(ctx.dur * 0.25, ctx.dur * 0.6, ctx.t);
  for (let i = 1; i < TRACKS.length; i++) ctx.T(TRACKS[i]);
  K.explode(g, { gap: 0.42, p });
  g.rotation.y = Math.sin(ctx.t * 0.35) * 0.12;
  flow.update(ctx.t);
}
"""


def fallback_code(directives: dict | None) -> str:
    d = directives or {}
    return (FALLBACK.replace("__ANCHORS__", json.dumps(d.get("requiredAnchors") or ["core"]))
            .replace("__TRACKS__", json.dumps(d.get("requiredTracks") or [])))
