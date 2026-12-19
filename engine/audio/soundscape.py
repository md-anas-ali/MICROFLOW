"""Auto-synced sound for the Blender engine.

plan_cues(): turns what the DIRECTOR decided (callout start, camera zoom, track start, counters, scene opening) into timed SFX cues -
so a "ding" lands exactly when a Bangla label appears and a "whoosh" when the camera dives, not at random.
mix(): real CC0 / public-domain clips from Openverse / Wikimedia Commons (blender_assets.AudioFetcher) when reachable, the numpy synth of sfx.py otherwise,
plus an optional low ambient bed. Same output contract as audio_mix.mix_scene (so the rest of the pipeline is unchanged).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from ..core import env, truthy
from . import sfx
from .voice import SR, decode as _decode, write_wav

TRACK_CUES = {"xray": "xray_scan", "explode": "mechanical_click", "cutaway": "mechanical_click", "open": "mechanical_click", "grow": "pop", "flow": "fluid_whoosh",
              "blood": "fluid_whoosh", "fluid": "fluid_whoosh", "pulse": "heartbeat", "heart": "heartbeat", "glow": "rise", "power": "rise", "rain": "rain", "zoom": "air_whoosh"}
FLUID_WORDS = ("blood", "water", "fluid", "liquid", "vessel", "vein", "artery", "flow", "stream", "ocean", "rain", "river", "bubble", "cell", "heart")
BEAT_WORDS = ("heart", "pulse", "beat", "alive", "life", "rhythm", "cardiac")
MECH_WORDS = ("gear", "engine", "piston", "motor", "lock", "latch", "mechanism", "switch", "valve", "click", "snap", "turbine", "assembly")
MAX_CUES = 9


def plan_cues(d: dict, dur: float, first: bool, style_cues: list[str], last: bool = False, hint: str = "") -> list[dict]:
    """[{cue, at (s), gain}] from the director's directives (camera keys, callouts, tracks, counters) + the scene text (`hint` = narration + 'show').
    Zack-style Foley: scene 1 opens with the HOOK BASS DROP, a heartbeat bed under body / pulse scenes, mechanical clicks on explode / cut-away,
    an X-ray scan on the 'xray' track, and EVERY scene ends with a whoosh (fluid for liquid scenes, airy otherwise) that lands on the cut."""
    h = (hint or "").lower()
    fluid = any(w in h for w in FLUID_WORDS)
    plan = [{"cue": "bass_drop" if first else "air_whoosh", "at": 0.0, "gain": 0.85 if first else 0.3}]
    if any(w in h for w in BEAT_WORDS):
        plan.append({"cue": "heartbeat", "at": 0.15 if not first else 1.2, "gain": 0.3})
    if any(w in h for w in MECH_WORDS) and not any(p["cue"] == "mechanical_click" for p in plan):
        plan.append({"cue": "mechanical_click", "at": min(dur * 0.45, 2.0), "gain": 0.3})
    cam = d.get("camera") or []
    for a, b in zip(cam, cam[1:]):                                              # a deep dive or a pull-back = a whoosh at the start of the move
        if a["dist"] > 0 and (b["dist"] / a["dist"] < 0.6 or b["dist"] / a["dist"] > 1.7) and a["t"] > 0.3:
            plan.append({"cue": "fluid_whoosh" if fluid else "air_whoosh", "at": a["t"], "gain": 0.3})
    for c in (d.get("callouts") or [])[:3]:
        plan.append({"cue": "ding", "at": c["from"], "gain": 0.26})
    for name, ks in list((d.get("tracks") or {}).items())[:3]:
        if ks and max(abs(k["v"]) for k in ks) > 0.5:
            t0 = next((k["t"] for k in ks if abs(k["v"]) > 0.05), ks[0]["t"])
            cue = next((v for k, v in TRACK_CUES.items() if k in name.lower()), None) or (style_cues[0] if style_cues else "rise")
            if cue in sfx.AMBIENT:
                continue
            plan.append({"cue": cue, "at": max(0.0, ks[0]["t"] if len(ks) < 2 else t0 - 0.1), "gain": 0.3 if cue != "heartbeat" else 0.26})
    for c in (d.get("counters") or [])[:1]:
        plan.append({"cue": "tick", "at": c["from"], "gain": 0.2})
    if not last:                                                                # transition whoosh: lands on the cut into the next scene
        plan.append({"cue": "fluid_whoosh" if fluid else "air_whoosh", "at": max(0.2, dur - 0.55), "gain": 0.34})
    plan.sort(key=lambda p: p["at"])
    out, lastat = [], {}
    for p in plan:                                                              # no two identical cues within 0.4 s (heartbeat 3 s), at most MAX_CUES per scene
        gap = 3.0 if p["cue"] == "heartbeat" else 0.4
        if p["at"] - lastat.get(p["cue"], -9) < gap or p["at"] >= dur - 0.05:
            continue
        lastat[p["cue"]] = p["at"]
        out.append({**p, "at": round(p["at"], 3)})
    return out[:MAX_CUES]


def _clip(x: np.ndarray, max_s: float, fade: float = 0.06) -> np.ndarray:
    x = x[: int(max_s * SR)].copy()
    n = min(len(x), int(fade * SR))
    if n > 4:
        x[-n:] *= np.linspace(1, 0, n)
        x[:n] *= np.linspace(0, 1, n)
    pk = float(np.max(np.abs(x))) if x.size else 0.0
    return x / pk * 0.8 if pk > 1e-4 else x


def duck_gain(voice: np.ndarray, n: int, depth: float = 0.45) -> np.ndarray:
    """Gain curve (1 = full level) that dips under the narration: 25 ms envelope follower, ~150 ms release, normalised to the voice's own loudness."""
    v = np.zeros(n, dtype=np.float32)
    v[: min(n, len(voice))] = np.abs(voice[:n])
    fast = np.convolve(v, np.ones(int(SR * 0.025), dtype=np.float32) / int(SR * 0.025), mode="same")
    ref = float(np.percentile(fast, 95)) or 1.0
    env = np.clip(fast / ref, 0.0, 1.0)
    rel = int(SR * 0.15)
    env = np.maximum(env, np.convolve(env, np.ones(rel, dtype=np.float32) / rel, mode="same"))     # hold a little after each word
    return (1.0 - depth * env).astype(np.float32)


def mix(voice_wav: Path, dur: float, plan: list[dict], ambient: str | None, out_wav: Path, fetcher, seed: int = 1, credits: list | None = None) -> dict:
    n = int(SR * dur)
    mx = np.zeros(n, dtype=np.float32)
    fx = np.zeros(n, dtype=np.float32)                  # ambient + cues: kept apart from the voice so they can be ducked under it
    v = _decode(voice_wav)
    mx[: min(n, len(v))] += v[:n] * 0.95
    used, online = [], 0
    if ambient:
        a = None
        hit = fetcher.sfx(ambient) if fetcher else None
        if hit:
            clip = _decode(hit[0])
            if clip.size > SR // 2:
                a = np.tile(clip, int(np.ceil(n / len(clip))) + 1)[:n] * 0.9
                online += 1
                credits is not None and credits.append(hit[1])
        if a is None and ambient in sfx.AMBIENT:
            a = sfx.cue_array(ambient, dur, seed)
        if a is not None:
            fx[: len(a)] += a[:n] * 0.10
            used.append(ambient)
    for i, p in enumerate(plan):
        cue = p["cue"]
        arr, hit = None, (fetcher.sfx(cue) if fetcher else None)
        if hit:
            arr = _clip(_decode(hit[0]), max(1.8, sfx.DURATIONS.get(cue, 0.0)))
            if arr.size > SR // 8:
                online += 1
                credits is not None and credits.append(hit[1])
            else:
                arr = None
        if arr is None and cue in sfx.CUES and cue not in sfx.AMBIENT:
            arr = sfx.cue_array(cue, 1.2, seed + i)             # synthesised Foley: always available, deterministic, no network
        if arr is None or not arr.size:
            continue
        at = int(max(0.0, min(dur - 0.05, float(p["at"]))) * SR)
        seg = arr[: max(0, n - at)]
        fx[at: at + len(seg)] += seg * float(min(1.0, max(0.05, p.get("gain", 0.4)))) * 0.55
        used.append(cue)
    if truthy("ENGINE_SFX_DUCK", True) and len(v):
        fx *= duck_gain(v, n, float(env("ENGINE_SFX_DUCK_DEPTH", "0.45")))
    mx += fx
    if float(np.max(np.abs(mx))) > 0.98:
        mx = np.tanh(mx * 1.2) / np.tanh(1.2)
    write_wav(mx, out_wav)
    return {"cues": used, "online_clips": online, "ambient": ambient, "peak": round(float(np.max(np.abs(mx))), 3)}
