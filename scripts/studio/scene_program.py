"""Scene program = the small, validated JSON the renderer plays. The model (Qwen3-8B) writes it by PICKING ready-made
library parts; this module clamps every number, drops unknown ids, sanitizes any free-hand SVG with svgsafe, and
fills what is missing, so a weak model can never produce something the renderer cannot play."""
from __future__ import annotations

import re
from typing import Any

from . import svgsafe
from .assetlib import HEXCOL, AssetError, Library

BG_KINDS = ("rural_day", "rural_dusk", "night", "river", "field", "room", "city", "plain")
ANIMS = ("none", "float", "pop", "slide_left", "slide_right", "slide_up", "sway", "pulse", "draw")
CAMS = ("push_in", "pull_out", "pan_left", "pan_right", "static")
LAYER_TYPES = ("peep", "asset", "icon", "svg", "card", "chart", "map", "title")
MAX_LAYERS = 14


def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x)) if x == x else default


def _col(v: Any, default: str) -> str:
    return v if isinstance(v, str) and HEXCOL.match(v) else default


def _txt(v: Any, n: int) -> str:
    return re.sub(r"[<>&\"\x00-\x1f]", "", str(v or "")).strip()[:n]


def normalize(obj: Any, *, mode: str, lib: Library, dur: float, actors: list[str], palette: dict, scene_idx: int) -> dict:
    """Return a clean scene program or raise ValueError (the caller then asks the model again / uses a backup)."""
    if not isinstance(obj, dict):
        raise ValueError("scene program must be an object")
    raw_layers = obj.get("layers")
    if not isinstance(raw_layers, list) or not raw_layers:
        raise ValueError("no layers")
    out_layers: list[dict] = []
    dropped: list[str] = []
    for n, L in enumerate(raw_layers[:MAX_LAYERS + 6]):
        if not isinstance(L, dict) or L.get("type") not in LAYER_TYPES:
            dropped.append(f"layer {n}: bad type")
            continue
        t = L["type"]
        c: dict[str, Any] = {"type": t, "x": _num(L.get("x"), 0.0, 1.0, 0.5), "y": _num(L.get("y"), 0.0, 1.0, 0.6),
                             "h": _num(L.get("h", L.get("scale")), 0.05, 0.9, 0.34),
                             "anim": L.get("anim") if L.get("anim") in ANIMS else "none",
                             "from": _num(L.get("from"), 0.0, max(0.0, dur - 0.3), 0.0),
                             "flip": bool(L.get("flip", False))}
        c["to"] = _num(L.get("to"), c["from"] + 0.3, dur, dur)
        try:
            if t == "peep":
                ch = str(L.get("character", ""))
                if not any(i.get("character") == ch for i in lib.items if i["lib"] == "open_peeps"):
                    raise AssetError(f"unknown peep {ch}")
                c.update(character=ch, emotion=str(L.get("emotion", "neutral")))
            elif t == "asset":
                lb, aid = str(L.get("lib", "")), str(L.get("id", ""))
                if lb not in lib.libs_for(mode) or not lib.has(lb, aid):
                    raise AssetError(f"unknown asset {lb}/{aid}")
                c.update(lib=lb, id=aid, variant=str(L.get("variant", "a")), ink=_col(L.get("ink"), palette["ink"]), accent=_col(L.get("accent"), palette["accent"]))
            elif t == "icon":
                nm = str(L.get("name", ""))
                if not lib.has("lucide", nm):
                    raise AssetError(f"unknown icon {nm}")
                c.update(name=nm, color=_col(L.get("color"), palette["accent"]), anim=c["anim"] if c["anim"] in ("none", "draw", "pop", "pulse", "float") else "draw")
            elif t == "svg":
                frag = svgsafe.sanitize_layer(L.get("markup") or L.get("svg"), f"s{scene_idx}x{n}")
                c.update(markup=frag)
            elif t == "card":
                c.update(title=_txt(L.get("title"), 24), value=_txt(L.get("value"), 14), color=_col(L.get("color"), palette["accent"]), meter=_num(L.get("meter"), 0.0, 1.0, -1.0))
                if not c["title"]:
                    raise AssetError("card without title")
            elif t == "chart":
                labels = [_txt(x, 10) for x in (L.get("labels") or [])][:6]
                vals = [_num(x, -1e6, 1e6, 0.0) for x in (L.get("values") or [])][:6]
                if len(vals) < 2 or len(labels) != len(vals):
                    raise AssetError("chart needs >=2 values and matching labels")
                c.update(kind="line" if L.get("kind") == "line" else "bar", labels=labels, values=vals, color=_col(L.get("color"), palette["accent"]))
            elif t == "map":
                def pt(v):
                    if not (isinstance(v, (list, tuple)) and len(v) == 2):
                        raise AssetError("map point")
                    return [_num(v[0], -180, 180, 0.0), _num(v[1], -85, 85, 0.0)]
                c.update(frm=pt(L.get("from")), dest=pt(L.get("to")), vehicle=L.get("vehicle") if L.get("vehicle") in ("plane", "bus", "train", "car", "ship", "dot") else "dot")
            elif t == "title":
                c.update(text=_txt(L.get("text"), 36), color=_col(L.get("color"), palette["ink"]))
                if not c["text"]:
                    raise AssetError("empty title")
            act = str(L.get("actor", ""))
            if act and act in actors and t in ("peep", "asset"):
                c["actor"] = act
        except (AssetError, svgsafe.UnsafeSvg, ValueError) as e:
            dropped.append(f"layer {n} ({t}): {str(e)[:60]}")
            continue
        out_layers.append(c)
    out_layers = out_layers[:MAX_LAYERS]
    visual = [l for l in out_layers if l["type"] in ("peep", "asset", "icon", "svg", "chart", "map", "card")]
    if not visual:
        raise ValueError("no usable visual layer (" + "; ".join(dropped[:4]) + ")")
    cam = obj.get("camera") if isinstance(obj.get("camera"), dict) else {}
    bg = obj.get("background") if isinstance(obj.get("background"), dict) else {}
    return {"layers": out_layers, "dropped": dropped,
            "background": {"kind": bg.get("kind") if bg.get("kind") in BG_KINDS else ("plain" if mode == "modern" else "rural_day")},
            "camera": {"move": cam.get("move") if cam.get("move") in CAMS else "push_in",
                       "zoom": _num(cam.get("zoom"), 1.0, 1.35, 1.12)}}


def fallback_program(*, mode: str, lib: Library, actors_cast: list[dict], palette: dict, dur: float) -> dict:
    """Used when no model produced a valid program: still a real picture (the cast standing on a plain stage)."""
    layers: list[dict] = []
    n = max(1, len(actors_cast))
    for i, a in enumerate(actors_cast[:3]):
        x = 0.5 if n == 1 else 0.28 + 0.44 * i / (min(n, 3) - 1)
        if mode == "storybook":
            layers.append({"type": "peep", "character": a["peep"], "emotion": "neutral", "x": x, "y": 0.62, "h": 0.4, "anim": "float", "actor": a["id"]})
        else:
            pose = "standing3" if lib.has("humaaans", "standing3") else "standing1"
            layers.append({"type": "asset", "lib": "humaaans", "id": pose, "variant": "abc"[i % 3], "x": x, "y": 0.62, "h": 0.5, "anim": "float", "actor": a["id"]})
    return {"layers": layers, "background": {"kind": "plain" if mode == "modern" else "rural_day"}, "camera": {"move": "push_in", "zoom": 1.1}, "dropped": ["fallback program"]}
