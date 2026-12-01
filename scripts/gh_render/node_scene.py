#!/usr/bin/env python3
"""Node-first scene render, run INSIDE the GitHub Actions job before render_scene.py.

Reads /tmp/scene_N_payload.json (written by Reset Scene Image and uploaded by gh-render), builds a
video_engine ScenePayload (characters, bubbles, environment, map, phone, camera, voice-driven
lip-sync envelope), runs `node video_engine/render_cli.mjs`, and on success writes the
animation + metadata that make_clip.py expects and drops a marker so the Pillow engine is skipped.

Always exits 0: any failure just leaves the marker absent, and the Pillow vector engine
(render_scene.py) runs as the automatic fallback.
"""
import base64, glob, json, os, re, shutil, subprocess, sys, array

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI = os.path.join(ROOT, "video_engine", "render_cli.mjs")
MARK = "/tmp/node_render_ok"
ASPECTS = ("9:16", "16:9", "1:1")
ENV_MAP = {"space": "space", "ocean": "ocean", "underwater": "ocean", "village": "village", "field": "village",
           "city": "city", "road": "city", "office": "room", "home": "room", "lab": "room"}
ROLES = ("hero", "friend", "elder", "female", "child")
OUTFITS = ("panjabi", "saree", "shirt", "jacket", "jersey")
EXPR = ("neutral", "happy", "worried", "surprised")
SIDES = ("left", "right", "up", "down")
WEATHER = ("none", "fog", "rain", "snow", "fire", "sparks", "ocean_waves")
FPS = 30


def say(msg):
    print("NODE_SCENE " + msg, flush=True)


def probe_duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def voice_envelope(path, frames):
    """Per-frame RMS loudness (0..1) of the voice, from 8 kHz mono PCM, one sample per video frame."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True)
    pcm = array.array("h")
    pcm.frombytes(r.stdout[: len(r.stdout) - (len(r.stdout) % 2)])
    per = 8000 // FPS
    out = []
    for f in range(frames):
        seg = pcm[f * per:(f + 1) * per]
        if not seg:
            out.append(0.0)
            continue
        out.append((sum(x * x for x in seg) / len(seg)) ** 0.5 / 32768.0)
    peak = max(out) or 1.0
    return [round(min(1.0, v / peak), 3) for v in out]


def decode_vs(b64):
    try:
        return json.loads(base64.b64decode(b64).decode("utf-8"))
    except Exception:
        return {}


def characters_from(vs):
    out = []
    for i, c in enumerate((vs.get("characters") or [])[:4]):
        if not isinstance(c, dict):
            continue
        out.append({
            "id": str(c.get("id") or "c%d" % i), "role": c.get("role") if c.get("role") in ROLES else "hero",
            "outfit": c.get("outfit") if c.get("outfit") in OUTFITS else "shirt",
            "x": min(0.95, max(0.05, float(c.get("x", 0.5)))), "y": min(0.95, max(0.6, float(c.get("y", 0.85)))),
            "scale": min(1.2, max(0.8, float(c.get("scale", 1)))), "facing": -1 if c.get("facing") == -1 else 1,
            "expression": c.get("expression") if c.get("expression") in EXPR else "neutral",
            "speaking": c.get("speaking") is True, "walking": False,
        })
    return out


def build_payload(idx):
    P = json.load(open("/tmp/scene_%d_payload.json" % idx, encoding="utf-8"))
    sv = lambda k: "" if P.get(k) is None else str(P.get(k))
    mp3 = "/tmp/scene_%d.mp3" % idx
    if not os.path.exists(mp3) or os.path.getsize(mp3) == 0:
        raise RuntimeError("voice file missing: " + mp3)
    dur = min(120.0, max(1.0, probe_duration(mp3) + 0.3))
    frames = int(round(dur * FPS))
    vs = decode_vs(sv("vector_scene_b64").strip())
    bg = (vs.get("background") or {}) if isinstance(vs.get("background"), dict) else {}
    top = str(bg.get("top", ""))
    background = top if re.fullmatch(r"#[0-9a-fA-F]{6}", top) else "#101828"
    aspect = P.get("aspect") if P.get("aspect") in ASPECTS else "9:16"
    title = sv("card_title").strip()
    payload = {
        "idx": idx, "durationSec": dur, "aspect": aspect,
        "mode": vs.get("style") if vs.get("style") in ("2d_story", "cartoon", "explainer", "documentary", "whiteboard", "infographic", "map", "motion_graphics") else "2d_story",
        "background": background,
        "image": "/tmp/scene_%d.jpg" % idx if os.path.exists("/tmp/scene_%d.jpg" % idx) else None,
        "lines": [{"text": title, "at": 0.2}] if title else [],
        "caption": sv("voiceSrtSafe").strip()[:160], "glow": [], "fontFamily": "Noto Sans Bengali",
        "voiceEnvelope": voice_envelope(mp3, frames),
    }
    chars = characters_from(vs)
    if chars:
        payload["characters"] = chars
    ids = [c["id"] for c in chars]
    bubbles = []
    for b in (vs.get("dialogue_bubbles") or [])[:3]:
        if isinstance(b, dict) and str(b.get("text", "")).strip() and ids:
            sp = b.get("speaker") if b.get("speaker") in ids else ids[0]
            bubbles.append({"text": str(b["text"])[:80], "speaker": sp, "side": b.get("side") if b.get("side") in SIDES else "up"})
    if bubbles:
        payload["bubbles"] = bubbles
    env_key = ENV_MAP.get(str(bg.get("env", "")))
    if env_key or vs.get("weather_fx") in WEATHER[1:]:
        payload["env"] = {"set": env_key or "village", "timeOfDay": "day",
                          "weather": vs.get("weather_fx") if vs.get("weather_fx") in WEATHER else "none"}
    mr = vs.get("map_route")
    if isinstance(mr, dict) and len(mr.get("from", [])) == 2 and len(mr.get("to", [])) == 2:
        payload["map"] = {"region": "bangladesh" if mr.get("region") == "bangladesh" else "world",
                          "route": {"from": [float(v) for v in mr["from"]], "to": [float(v) for v in mr["to"]],
                                    "vehicle": mr.get("vehicle") if mr.get("vehicle") in ("bus", "plane", "train", "car") else "car"}}
    if isinstance(vs.get("phone_ui"), str) and vs["phone_ui"].strip():
        payload["phoneText"] = vs["phone_ui"].strip()[:60]
    cam = vs.get("camera") if isinstance(vs.get("camera"), dict) else {}
    if cam.get("move") in ("zoom_in", "pan_left", "pan_right"):
        payload["camera"] = {"move": cam["move"], "amount": 0.3}
    return payload, mp3, dur


def main():
    files = sorted(glob.glob("/tmp/scene_*_payload.json"))
    if not files:
        say("no payload, Pillow engine will run")
        return 0
    idx = int(re.search(r"scene_(\d+)_payload", files[0]).group(1))
    try:
        payload, mp3, dur = build_payload(idx)
    except Exception as e:
        say("scene %d payload build failed (%s), Pillow engine will run" % (idx, e))
        return 0
    pp = "/tmp/node_scene_%d.json" % idx
    out = "/tmp/scene_%d_anim.mp4" % idx
    json.dump(payload, open(pp, "w", encoding="utf-8"), ensure_ascii=False)
    if not os.path.exists(CLI):
        say("render_cli.mjs missing at " + CLI + ", Pillow engine will run")
        return 0
    if shutil.which("node") is None:
        say("node not on PATH, Pillow engine will run")
        return 0
    try:
        rc = subprocess.run(["node", CLI, "--payload", pp, "--out", out], cwd=ROOT, timeout=1500).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    if rc == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
        json.dump({"engine": "remotion_node", "draws_card": True, "captions_burned": False, "offset": 0.0},
                  open("/tmp/scene_%d_anim.json" % idx, "w"))
        open(MARK, "w").write(str(idx))
        say("NODE_RENDER_OK scene %d (%.1fs)" % (idx, dur))
    else:
        say("NODE_RENDER_FAILED scene %d rc=%s, Pillow engine will run" % (idx, rc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
