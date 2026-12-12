"""Director JSON -> timed camera / tracks / callouts / counters (every time snapped to a spoken word)."""
from __future__ import annotations

import re

NAME_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}$")
EASES = ("linear", "in", "out", "inOut", "soft", "back")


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


def normalize_directives(raw: dict, words: list[dict], dur: float, lang=None) -> dict:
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
    # ---- callouts (label in the video language + leader line to a 3D anchor)
    callouts, sides = [], ["right", "left"]
    for c in (raw.get("callouts") or [])[:4]:
        if not isinstance(c, dict):
            continue
        a, title = _name(c.get("anchor")), str(c.get("title") or "").strip()[:30]
        sub = str(c.get("sub") or "").strip()[:44]
        t0 = resolve_at(c.get("from"), words, dur, None)
        if not a or not title or t0 is None or (lang and not (lang.matches(title) or lang.matches(sub))):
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
