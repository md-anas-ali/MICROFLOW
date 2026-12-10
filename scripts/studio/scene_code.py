"""Zero-asset scene code: validation of what the AI model WRITES (characters, backgrounds, props, camera, effects).

The model never picks a ready-made part. It writes
  * a character RIG   (body / head / arm as SVG, 8 facial expressions, a talking mouth, a blink)      -> build_rig()
  * a SCENE           (parallax background layers, props, actor choreography, info cards, camera path, effects) -> build_scene()
and the renderer (video_engine/src/lib/CodeScene.tsx, a Remotion composition) plays them.

Why JSON + sanitized SVG and not raw TSX written by the model: model output is untrusted, and the render job runs next to
the secrets of the workflow. So the model writes SVG (shapes, gradients, soft glows) plus a small animation language,
this module checks it with svgsafe (allow-list), clamps every number, and the Remotion component is fixed code.

Every error message here is written for the MODEL: it is sent back to the model verbatim (see Finder.ask repair rounds and
Pipeline.compose), so the model can fix its own drawing. Times are fractions 0..1 of the scene; the pipeline converts them.
"""
from __future__ import annotations

import io
import re
from typing import Any

from . import procedural, svgsafe
from .common import log

BG_KINDS = ("rural_day", "rural_dusk", "night", "river", "field", "room", "city", "plain")
CAMS = ("push_in", "pull_out", "pan_left", "pan_right", "static")
EMOTIONS = procedural.EMOTIONS
PARTICLES = ("none", "dust", "snow", "rain", "sparkle", "leaves", "embers", "hearts", "fireflies", "bubbles")
LIGHTS = ("none", "warm", "cool", "golden", "night")
ENTERS = ("none", "slide_left", "slide_right", "pop", "drop")
ANIMS = ("none", "float", "sway", "pulse", "spin", "bob", "drift", "flicker", "pop", "fade_in", "slide_in", "wipe")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
MAX_BG, MAX_PROPS, MAX_CARDS = 5, 6, 3
MIN_BG_NODES = 14


class ArtError(ValueError):
    """The drawing/scene cannot be used. The text says what to change (it is sent back to the model)."""


# ------------------------------------------------------------------ helpers ----
def _num(v: Any, lo: float, hi: float, default: float) -> float:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return max(lo, min(hi, x)) if x == x else default


def _col(v: Any, default: str) -> str:
    return v if isinstance(v, str) and HEX.match(v) else default


def _txt(v: Any, n: int) -> str:
    return re.sub(r"[<>&\"\x00-\x1f]", "", str(v or "")).strip()[:n]


def _nodes(markup: str) -> int:
    return len(re.findall(r"<(?!/)[A-Za-z]", markup))


def clean_anim(a: Any, default: str = "none") -> dict:
    a = a if isinstance(a, dict) else ({"kind": a} if isinstance(a, str) else {})
    kind = a.get("kind") if a.get("kind") in ANIMS else default
    return {"kind": kind, "amp": _num(a.get("amp"), 0, 30, 6), "hz": _num(a.get("hz"), 0.05, 3.0, 0.6), "deg": _num(a.get("deg"), 0, 40, 6),
            "dist": _num(a.get("dist"), 0, 400, 120), "delay": _num(a.get("delay"), 0, 1, 0), "from": str(a.get("from", "left"))[:5]}


def _frag(markup: Any, prefix: str, what: str, max_bytes: int | None = None) -> str:
    try:
        return svgsafe.sanitize_layer(markup, prefix, max_bytes)
    except svgsafe.UnsafeSvg as e:
        raise ArtError(f"{what}: {e}") from e


# ------------------------------------------------------- optional raster check ----
def _alpha(svg_inner: str, vb: tuple[int, int], out_w: int):
    """Rasterize with cairosvg when it is installed (it is on the runner). Returns an HxW alpha array or None."""
    try:
        import cairosvg
        import numpy as np
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    w, h = vb
    doc = f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' width='{out_w}' height='{int(out_w * h / w)}'>{svg_inner}</svg>"
    try:
        png = cairosvg.svg2png(bytestring=doc.encode("utf-8"))
        return np.asarray(Image.open(io.BytesIO(png)).convert("RGBA"))[:, :, 3].astype("float32"), out_w / w
    except Exception as e:  # noqa: BLE001 - a renderer limitation must never reject good art
        log("art", f"raster check skipped ({type(e).__name__})")
        return None


def _rgb_std(svg_inner: str, vb: tuple[int, int], out_w: int):
    try:
        import cairosvg
        import numpy as np
        from PIL import Image
    except Exception:  # noqa: BLE001
        return None
    w, h = vb
    doc = f"<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 {w} {h}' width='{out_w}' height='{int(out_w * h / w)}'>{svg_inner}</svg>"
    try:
        im = Image.open(io.BytesIO(cairosvg.svg2png(bytestring=doc.encode("utf-8", "replace"), background_color="#ffffff"))).convert("RGB")
        return float(np.asarray(im.convert("L"), dtype="float32").std())
    except Exception as e:  # noqa: BLE001
        log("art", f"raster check skipped ({type(e).__name__})")
        return None


# ------------------------------------------------------------------- rigs ----
def build_rig(raw: Any, char_id: str, tags: list[str], idx: int, *, source: str = "ai") -> dict:
    """Validate/sanitize a character rig (AI-written or procedural). Raises ArtError with a fix instruction."""
    if not isinstance(raw, dict):
        raise ArtError("answer must be one JSON object with body, head, arm ...")
    look = procedural.pick_look(tags, idx)
    p = f"r{char_id}"
    body = _frag(raw.get("body"), p + "b_", "body", 30_000)
    head = _frag(raw.get("head"), p + "h_", "head", 30_000)
    arm = _frag(raw.get("arm"), p + "a_", "arm", 12_000) if raw.get("arm") else ""
    front = _frag(raw["front"], p + "fr_", "front", 8_000) if raw.get("front") and len(str(raw["front"])) > 8 else ""
    if source == "ai":
        if _nodes(body) < 7:
            raise ArtError(f"body has only {_nodes(body)} shapes: draw legs, shoes, torso with a gradient, clothes details, one hanging arm (at least 8 shapes)")
        if _nodes(head) < 7:
            raise ArtError(f"head has only {_nodes(head)} shapes: draw head ellipse (gradient), ears, hair, nose, cheeks (at least 8 shapes) - but NO eyes, brows or mouth")
        if not arm:
            raise ArtError("arm is missing: draw the RIGHT arm hanging straight down from the shoulder pivot")
    skin = _col(raw.get("skin"), look["skin"])
    hp = raw.get("head_pivot") if isinstance(raw.get("head_pivot"), (list, tuple)) and len(raw["head_pivot"]) == 2 else [100, 162]
    ap = raw.get("arm_pivot") if isinstance(raw.get("arm_pivot"), (list, tuple)) and len(raw["arm_pivot"]) == 2 else [148, 192]
    hp = [_num(hp[0], 80, 120, 100), _num(hp[1], 140, 180, 162)]
    ap = [_num(ap[0], 120, 180, 148), _num(ap[1], 170, 215, 192)]

    # faces: the model's own expressions where valid, procedural ones for the rest (same face-layout contract)
    hair = _col(raw.get("hair"), look["hair"])
    shared_talk = raw.get("talk") if isinstance(raw.get("talk"), str) else ""
    faces: dict[str, dict] = {}
    given = 0
    fr = raw.get("faces") if isinstance(raw.get("faces"), dict) else {}
    for emo in EMOTIONS:
        item = fr.get(emo)
        face_src = item.get("face") if isinstance(item, dict) else (item if isinstance(item, str) else None)
        talk_src = (item.get("talk") if isinstance(item, dict) else None) or shared_talk
        face = talk = None
        if face_src:
            try:
                face = _frag(face_src, f"{p}f{emo[:3]}_", f"face '{emo}'", 6_000)
                given += 1
            except ArtError as e:
                if source == "ai":
                    log("art", f"{char_id}: {e}; procedural {emo} face used")
        if talk_src:
            try:
                talk = _frag(talk_src, f"{p}t{emo[:3]}_", f"talk mouth '{emo}'", 3_000)
            except ArtError:
                talk = None
        faces[emo] = {"face": face or _frag(procedural.face_svg(emo, hair), f"{p}f{emo[:3]}_", "procedural face"),
                      "talk": talk or _frag(procedural.talk_svg(emo), f"{p}t{emo[:3]}_", "procedural talk")}
    if source == "ai" and fr and given < 4:
        raise ArtError(f"only {given} usable facial expressions; write at least 5 of: {', '.join(EMOTIONS)}")
    try:
        blink = _frag(raw.get("blink"), p + "bl_", "blink", 3_000) if raw.get("blink") else ""
    except ArtError:
        blink = ""
    if not blink:
        blink = _frag(f"<g><ellipse cx='80' cy='112' rx='12' ry='12' fill='{skin}'/><ellipse cx='120' cy='112' rx='12' ry='12' fill='{skin}'/>"
                      "<path d='M70 113 Q80 118 90 113 M110 113 Q120 118 130 113' fill='none' stroke='#2a1a10' stroke-width='3' stroke-linecap='round'/></g>", p + "bl_", "blink")
    rig = {"id": char_id, "vb": [0, 0, 200, 420], "body": body, "head": head, "front": front, "arm": arm or _frag(
        f"<g><path d='M148 196 Q164 232 162 276' fill='none' stroke='{procedural.shade(look['shirt'], -0.1)}' stroke-width='18' stroke-linecap='round'/><circle cx='162' cy='284' r='9' fill='{skin}'/></g>", p + "a_", "arm"),
        "head_pivot": hp, "arm_pivot": ap, "faces": faces, "blink": blink, "skin": skin, "source": source, "ai_faces": given}
    if source == "ai":
        _check_rig_pixels(rig)
    return rig


def _check_rig_pixels(rig: dict) -> None:
    """The face-layout contract: the head covers the face area, the body covers the chest. Needs cairosvg (present on the runner)."""
    a = _alpha(rig["head"], (200, 420), 200)
    if a is not None:
        arr, k = a
        for (x, y, nm) in ((100, 112, "centre"), (80, 112, "left eye spot"), (120, 112, "right eye spot"), (100, 140, "mouth spot")):
            if arr[int(y * k), int(x * k)] < 128:
                raise ArtError(f"the head does not cover the {nm} ({x},{y}). The head must be an ellipse centred at (100,112), rx about 46, ry about 54, so that the face can be drawn on it")
        if arr[int(25 * k), int(100 * k)] > 200 and arr[int(5 * k), int(100 * k)] > 200:
            raise ArtError("the head is far too big/tall: keep it inside y 50..170")
    b = _alpha(rig["body"], (200, 420), 200)
    if b is not None:
        arr, k = b
        if arr[int(235 * k), int(100 * k)] < 128:
            raise ArtError("the torso does not cover (100,235): draw the torso between y 175 and y 285, centred at x=100")
        cover = float((arr > 128).mean())
        if cover < 0.12:
            raise ArtError("the body is too small or empty: fill the 200x420 canvas (legs to y=410, torso y 175-285)")


# ----------------------------------------------------------------- scenes ----
def _anim_or_default(v: Any, default: str) -> dict:
    return clean_anim(v, default)


def build_scene(obj: Any, *, sb: dict, palette: dict, scene_idx: int, actor_ids: list[str], source: str = "ai") -> dict:
    """Validate/sanitize one AI-written scene. `sb` is the storyboard scene (actors/camera defaults). Raises ArtError."""
    if not isinstance(obj, dict):
        raise ArtError("answer must be one JSON object with background, props, camera, fx ...")
    sp = f"s{scene_idx}"
    # ---- background layers
    raw_bg = obj.get("background")
    if isinstance(raw_bg, dict):
        raw_bg = raw_bg.get("layers")
    if not isinstance(raw_bg, list) or not raw_bg:
        raise ArtError("'background' must be a list of 3-5 SVG layers [{svg, depth, anim}] drawn on a 540x960 canvas: sky gradient, far shapes, mid shapes, ground, foreground details")
    bg: list[dict] = []
    for i, L in enumerate(raw_bg[:MAX_BG]):
        if not isinstance(L, dict):
            raise ArtError(f"background layer {i + 1} is not an object")
        bg.append({"svg": _frag(L.get("svg"), f"{sp}bg{i}_", f"background layer {i + 1}"), "depth": _num(L.get("depth"), 0.0, 1.0, i / max(1, len(raw_bg) - 1)),
                   "anim": clean_anim(L.get("anim"), "none")})
    if source == "ai":
        n = sum(_nodes(l["svg"]) for l in bg)
        if n < MIN_BG_NODES:
            raise ArtError(f"background is too plain ({n} shapes): add far hills, trees/buildings, ground texture, clouds, light - at least {MIN_BG_NODES} shapes in total")
        if not any(re.search(r"<(linearGradient|radialGradient)", l["svg"]) for l in bg):
            raise ArtError("background has no gradient: the sky layer must use a <linearGradient> and the light a <radialGradient>")
        std = _rgb_std("".join(l["svg"] for l in bg), (540, 960), 135)
        if std is not None and std < 7:
            raise ArtError("the background renders almost flat/blank: use contrasting colours, shapes that cover the canvas (0..540 x 0..960) and a gradient")
    # ---- props
    props: list[dict] = []
    for i, P in enumerate((obj.get("props") or [])[:MAX_PROPS + 2]):
        if not isinstance(P, dict):
            continue
        try:
            frag = _frag(P.get("svg"), f"{sp}pr{i}_", f"prop {i + 1}", 20_000)
        except ArtError as e:
            if source == "ai" and i < 2:
                log("art", f"scene {scene_idx + 1}: dropped prop {i + 1} ({str(e)[:90]})")
            continue
        fr = _num(P.get("from"), 0.0, 0.9, 0.0)
        props.append({"svg": frag, "x": _num(P.get("x"), 0.0, 1.0, 0.5), "y": _num(P.get("y"), 0.0, 1.0, 0.6), "h": _num(P.get("h"), 0.05, 0.6, 0.2),
                      "z": "front" if P.get("z") == "front" else "back", "from": fr, "to": _num(P.get("to"), fr + 0.1, 1.0, 1.0),
                      "flip": bool(P.get("flip")), "anim": clean_anim(P.get("anim"), "float")})
        if len(props) >= MAX_PROPS:
            break
    # ---- actors (positions come from the storyboard; the model adds the acting)
    sbmap = {a["id"]: a for a in sb.get("actors", [])}
    given = {str(a.get("id")): a for a in (obj.get("actors") or []) if isinstance(a, dict)}
    actors: list[dict] = []
    for aid in actor_ids:
        if aid not in sbmap:
            continue
        base, g = sbmap[aid], given.get(aid, {})
        track = []
        for k in (g.get("emotions") or g.get("emotion_track") or [])[:5]:
            if isinstance(k, dict) and k.get("emotion") in EMOTIONS:
                track.append({"at": _num(k.get("at"), 0.0, 1.0, 0.0), "emotion": k["emotion"]})
        track.sort(key=lambda k: k["at"])
        actors.append({"id": aid, "x": _num(g.get("x"), 0.08, 0.92, base["x"]), "y": _num(g.get("y"), 0.5, 0.78, base["y"]), "h": _num(g.get("h"), 0.25, 0.55, base["h"]),
                       "flip": bool(g.get("flip", base.get("flip", False))), "enter": g.get("enter") if g.get("enter") in ENTERS else "slide_left" if base["x"] < 0.5 else "slide_right",
                       "gesture": bool(g.get("gesture", True)), "emotion": base.get("emotion", "neutral"), "track": track})
    # ---- cards / chart / title
    cards = []
    for c in (obj.get("cards") or [])[:MAX_CARDS]:
        if isinstance(c, dict) and _txt(c.get("title"), 26):
            cards.append({"title": _txt(c["title"], 26), "value": _txt(c.get("value"), 14), "color": _col(c.get("color"), palette["accent"]), "meter": _num(c.get("meter"), 0.0, 1.0, -1.0),
                          "x": _num(c.get("x"), 0.2, 0.8, 0.5), "y": _num(c.get("y"), 0.08, 0.3, 0.16), "from": _num(c.get("from"), 0.0, 0.9, 0.25)})
    chart = None
    ch = obj.get("chart")
    if isinstance(ch, dict):
        labels = [_txt(x, 10) for x in (ch.get("labels") or [])][:6]
        vals = [_num(x, -1e6, 1e6, 0.0) for x in (ch.get("values") or [])][:6]
        if len(vals) >= 2 and len(labels) == len(vals):
            chart = {"kind": "line" if ch.get("kind") == "line" else "bar", "labels": labels, "values": vals, "color": _col(ch.get("color"), palette["accent"]),
                     "x": _num(ch.get("x"), 0.3, 0.7, 0.5), "y": _num(ch.get("y"), 0.2, 0.7, 0.4), "h": _num(ch.get("h"), 0.14, 0.4, 0.26), "from": _num(ch.get("from"), 0.0, 0.9, 0.3)}
    title = None
    tt = obj.get("title")
    if isinstance(tt, dict) and _txt(tt.get("text"), 36):
        title = {"text": _txt(tt["text"], 36), "color": _col(tt.get("color"), palette["ink"]), "from": _num(tt.get("from"), 0.0, 0.8, 0.05), "to": _num(tt.get("to"), 0.2, 1.0, 0.6)}
    # ---- camera: a path of keys (zoom + centre), smooth in the renderer
    cam = obj.get("camera") if isinstance(obj.get("camera"), dict) else {}
    keys = []
    for k in (cam.get("keys") or [])[:5]:
        if isinstance(k, dict):
            keys.append({"at": _num(k.get("at"), 0.0, 1.0, 0.0), "zoom": _num(k.get("zoom"), 1.0, 1.5, 1.1), "x": _num(k.get("x"), 0.3, 0.7, 0.5), "y": _num(k.get("y"), 0.3, 0.7, 0.5)})
    keys.sort(key=lambda k: k["at"])
    if len(keys) < 2:
        keys = camera_keys(sb.get("camera", {}))
    fx_in = obj.get("fx") if isinstance(obj.get("fx"), dict) else {}
    fx = {"particles": fx_in.get("particles") if fx_in.get("particles") in PARTICLES else "dust", "intensity": _num(fx_in.get("intensity"), 0.0, 1.0, 0.4),
          "vignette": _num(fx_in.get("vignette"), 0.0, 0.7, 0.25), "light": fx_in.get("light") if fx_in.get("light") in LIGHTS else "none", "grain": _num(fx_in.get("grain"), 0.0, 0.5, 0.0)}
    return {"bg": bg, "props": props, "actors": actors, "cards": cards, "chart": chart, "title": title, "camera": {"keys": keys, "shake": _num(cam.get("shake"), 0.0, 1.0, 0.0)},
            "fx": fx, "source": source}


def camera_keys(c: dict) -> list[dict]:
    """Storyboard move -> camera path (so even a failed/simple answer has a smooth, motivated camera)."""
    move, z = c.get("move", "push_in"), _num(c.get("zoom"), 1.0, 1.4, 1.12)
    if move == "pull_out":
        return [{"at": 0.0, "zoom": z, "x": 0.5, "y": 0.52}, {"at": 1.0, "zoom": 1.0, "x": 0.5, "y": 0.5}]
    if move == "pan_left":
        return [{"at": 0.0, "zoom": z, "x": 0.56, "y": 0.5}, {"at": 1.0, "zoom": z, "x": 0.44, "y": 0.5}]
    if move == "pan_right":
        return [{"at": 0.0, "zoom": z, "x": 0.44, "y": 0.5}, {"at": 1.0, "zoom": z, "x": 0.56, "y": 0.5}]
    if move == "static":
        return [{"at": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5}, {"at": 1.0, "zoom": 1.0, "x": 0.5, "y": 0.5}]
    return [{"at": 0.0, "zoom": 1.0, "x": 0.5, "y": 0.5}, {"at": 1.0, "zoom": z, "x": 0.5, "y": 0.56}]


def fallback_scene(*, sb: dict, palette: dict, scene_idx: int, actor_ids: list[str]) -> dict:
    """Drawn by code from scratch (procedural.py) - used only when the model could not produce a valid scene."""
    bg = procedural.make_background(sb.get("setting", "plain"), palette, scene_idx + 1)
    props = []
    for i, nm in enumerate(sb.get("props", [])[:3]):
        svg = procedural.make_prop(nm, palette, scene_idx)
        if svg:
            props.append({"svg": svg, "x": 0.18 + 0.64 * (i % 2), "y": 0.7 - 0.08 * i, "h": 0.18, "anim": {"kind": "float"}})
    obj = {"background": bg, "props": props, "fx": {"particles": "dust", "intensity": 0.35, "vignette": 0.25, "light": "none"}}
    sc = build_scene(obj, sb=sb, palette=palette, scene_idx=scene_idx, actor_ids=actor_ids, source="procedural")
    sc["source"] = "procedural"
    return sc
