"""Stage 4 - Motion director. plan.json (+word timings, assets) -> payloads/N.json for the Remotion engine.
Icons appear when their word is spoken; footage + camera + transition + gestures vary every scene."""
import os, sys
from common import jload, jsave
CAM = ["zoom_in", "pan_right", "zoom_out", "pan_left"]; TR = ["slide", "zoom", "wipe", "fade"]; EXPR = {"calm": "neutral", "tense": "worried", "happy": "happy", "sad": "sad", "curious": "surprised"}
def icon_times(s):
    ws = s.get("words") or []; d = s.get("duration", 4); n = max(1, len(ws)); out = []
    for ic in s.get("icon_svgs", []):
        k = min(int(ic["at"] * n), n - 1); at = ws[k]["s"] - 0.1 if ws else ic["at"] * d
        out.append({"metaphor": ic["en"], "at": round(max(0, at), 2), "svg": ic.get("svg")})
    out.sort(key=lambda x: x["at"])
    for a, b in zip(out, out[1:]): a["until"] = b["at"] + 0.3
    return [x for x in out if x["svg"]] or [{"metaphor": "lightbulb", "at": 0.2}]
def glow(s): return [{"w": w["w"], "at": w["s"]} for w in s.get("words", []) if any(k and k in w["w"] for k in s.get("keywords", []))] or [w["w"] for w in s.get("words", []) if any(k and k in w["w"] for k in s.get("keywords", []))]
def build(s, i, n):
    cam = s.get("camera", "push"); mv = CAM[i % 4] if cam == "push" else {"pull": "zoom_out", "pan": "pan_right"}.get(cam, "hold")
    seq = icon_times(s)
    p = {"idx": i, "durationSec": s["duration"], "aspect": "9:16", "mode": "2d_story", "background": "#101828", "image": None, "bgVideo": s.get("bgVideo"),
         "lines": [s["text"]], "caption": s["text"], "glow": [g["w"] if isinstance(g, dict) else g for g in glow(s)], "fontFamily": "Noto Sans Bengali", "sceneTransition": TR[i % 4],
         "camera": {"move": mv, "amount": 0.08}, "emotion": s.get("mood", "calm"),
         "characters": [{"id": "narrator", "role": "hero", "outfit": "shirt", "x": 0.78, "y": 0.85, "scale": 0.85, "facing": -1, "expression": EXPR.get(s.get("mood"), "neutral"), "speaking": True,
                         "walking": False, **({"gesture": s["gesture"]} if s.get("gesture") in ("point", "count", "wave", "thumbs_up") else ({"action": "wave"} if i == 0 else {}))}],
         "edu": {"kind": "metaphor", "metaphor": seq[0]["metaphor"], "sequence": seq}, "env": {"set": "abstract", "timeOfDay": "dusk", "weather": "none"}}
    return p
FRAME = {"wide": "wide", "medium": "medium", "close_up": "close_up"}
def build_story(s, i, cast, dur_total=None):
    byid = {c["id"]: c for c in cast}; pres = s["present"]; n = len(pres); d = s["duration"]; ws = s.get("words") or []
    xs = [0.5] if n == 1 else [0.2 + 0.6 * k / (n - 1) for k in range(n)]
    chars = []
    for k, cid in enumerate(pres):
        c = byid[cid]; sp = cid == s["speaker"]
        chars.append({"id": cid, "role": c.get("role", "hero"), "outfit": c.get("outfit", "shirt"), "x": round(xs[k], 2), "y": 0.85, "scale": 0.8 if n < 3 else 0.7, "facing": 1 if xs[k] < 0.5 else -1,
                      "expression": EXPR.get(s.get("mood"), "neutral"), "speaking": sp, "walking": False, "gender": c.get("gender", "male"), **({"name": c["name"]} if c.get("name") else {}),
                      **({"gesture": "open"} if sp else {}), "gazeTarget": s["speaker"] if not sp else "camera"})
    bubbles = []
    for j, x in enumerate(s.get("dialogue", [])):
        at = ws[min(len(ws) - 1, j * max(1, len(ws) // max(1, len(s["dialogue"]))))]["s"] if ws else j * d / 3
        bubbles.append({"text": x["text"], "speaker": x["speaker"], "side": "up", "at": round(at, 2), "until": round(min(d, at + 2.6), 2), "tone": "say"})
    fr = FRAME.get(s.get("framing"), "medium"); mv = {"push": "zoom_in", "pull": "zoom_out", "pan": "pan_right"}.get(s.get("camera"), "hold")
    cuts = [{"at": 0, "framing": fr}] + ([{"at": round(d * 0.55, 2), "framing": "medium" if fr != "medium" else "wide"}] if d > 3.2 else [])
    p = {"idx": i, "durationSec": d, "aspect": "9:16", "mode": "2d_story", "background": "#0b1020", "image": None, "bgVideo": None, "lines": [{"text": "", "at": 0}][:0], "caption": s["text"],
         "glow": [w["w"] for w in ws if any(k and k in w["w"] for k in s.get("keywords", []))], "fontFamily": "Noto Sans Bengali", "sceneTransition": TR[i % 4],
         "camera": {"move": mv, "amount": 0.06, "cuts": cuts}, "emotion": s.get("mood", "calm"), "characters": chars, "bubbles": bubbles,
         "env": {"set": s["place"], "timeOfDay": s["time"], "weather": s["weather"], "traffic": s.get("traffic", 0), "crowd": 6 if s["place"] in ("dhaka", "city") else 0}}
    if s.get("map"):
        mp = s["map"]; p["map"] = {"region": "bangladesh", "route": {"from": mp["from"], "to": mp["to"], "vehicle": "car"}, "pins": mp.get("pins") or [], "label": ""}
        p["mode"] = "map"; p["characters"] = []; p["bubbles"] = []; p["env"] = None
    return p
if __name__ == "__main__":
    plan = jload(sys.argv[1]); os.makedirs(sys.argv[2], exist_ok=True)
    story = plan.get("kind") == "story"
    for i, s in enumerate(plan["scenes"]): jsave(f"{sys.argv[2]}/{i}.json", build_story(s, i, plan["cast"]) if story else build(s, i, len(plan["scenes"])))
    print("payloads:", len(plan["scenes"]))
