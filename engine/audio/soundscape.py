"""Auto-synced sound for the Blender engine.

plan_cues(): turns what the DIRECTOR decided (callout start, camera zoom, track start, counters, scene opening) into timed SFX cues -
so a "ding" lands exactly when a Bangla label appears and a "whoosh" when the camera dives, not at random.
mix(): real CC0 / public-domain clips from Openverse / Wikimedia Commons (blender_assets.AudioFetcher) when reachable, the numpy synth of sfx.py otherwise,
plus an optional low ambient bed. Same output contract as audio_mix.mix_scene (so the rest of the pipeline is unchanged).
"""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import sfx
from .voice import SR, decode as _decode, write_wav

TRACK_CUES = {"explode": "servo", "open": "servo", "grow": "pop", "flow": "rise", "glow": "rise", "power": "rise", "rain": "rain", "zoom": "whoosh"}


def plan_cues(d: dict, dur: float, first: bool, style_cues: list[str]) -> list[dict]:
    """[{cue, at (s), gain}] from the director's directives (camera keys, callouts, tracks, counters)."""
    plan = [{"cue": "impact" if first else "whoosh", "at": 0.0, "gain": 0.5 if first else 0.35}]
    cam = d.get("camera") or []
    for a, b in zip(cam, cam[1:]):                                              # a deep dive or a pull-back = a whoosh at the start of the move
        if a["dist"] > 0 and (b["dist"] / a["dist"] < 0.6 or b["dist"] / a["dist"] > 1.7) and a["t"] > 0.3:
            plan.append({"cue": "whoosh", "at": a["t"], "gain": 0.32})
    for c in (d.get("callouts") or [])[:3]:
        plan.append({"cue": "ding", "at": c["from"], "gain": 0.3})
    for name, ks in list((d.get("tracks") or {}).items())[:2]:
        if ks and max(abs(k["v"]) for k in ks) > 0.5:
            t0 = next((k["t"] for k in ks if abs(k["v"]) > 0.05), ks[0]["t"])
            cue = next((v for k, v in TRACK_CUES.items() if k in name), None) or (style_cues[0] if style_cues else "rise")
            if cue in sfx.AMBIENT:
                continue
            plan.append({"cue": cue, "at": max(0.0, ks[0]["t"] if len(ks) < 2 else t0 - 0.1), "gain": 0.34})
    for c in (d.get("counters") or [])[:1]:
        plan.append({"cue": "tick", "at": c["from"], "gain": 0.22})
    plan.sort(key=lambda p: p["at"])
    out, last = [], {}
    for p in plan:                                                              # no two identical cues within 0.4 s, at most 6 cues per scene
        if p["at"] - last.get(p["cue"], -9) < 0.4 or p["at"] >= dur - 0.1:
            continue
        last[p["cue"]] = p["at"]
        out.append({**p, "at": round(p["at"], 3)})
    return out[:6]


def _clip(x: np.ndarray, max_s: float, fade: float = 0.06) -> np.ndarray:
    x = x[: int(max_s * SR)].copy()
    n = min(len(x), int(fade * SR))
    if n > 4:
        x[-n:] *= np.linspace(1, 0, n)
        x[:n] *= np.linspace(0, 1, n)
    pk = float(np.max(np.abs(x))) if x.size else 0.0
    return x / pk * 0.8 if pk > 1e-4 else x


def mix(voice_wav: Path, dur: float, plan: list[dict], ambient: str | None, out_wav: Path, fetcher, seed: int = 1, credits: list | None = None) -> dict:
    n = int(SR * dur)
    mx = np.zeros(n, dtype=np.float32)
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
            mx[: len(a)] += a[:n] * 0.10
            used.append(ambient)
    for i, p in enumerate(plan):
        cue = p["cue"]
        arr, hit = None, (fetcher.sfx(cue) if fetcher else None)
        if hit:
            arr = _clip(_decode(hit[0]), 1.8)
            if arr.size > SR // 8:
                online += 1
                credits is not None and credits.append(hit[1])
            else:
                arr = None
        if arr is None and cue in sfx.CUES and cue not in sfx.AMBIENT:
            arr = sfx.cue_array(cue, 1.2, seed + i)
        if arr is None or not arr.size:
            continue
        at = int(max(0.0, min(dur - 0.05, float(p["at"]))) * SR)
        seg = arr[: max(0, n - at)]
        mx[at: at + len(seg)] += seg * float(min(1.0, max(0.05, p.get("gain", 0.4)))) * 0.55
        used.append(cue)
    if float(np.max(np.abs(mx))) > 0.98:
        mx = np.tanh(mx * 1.2) / np.tanh(1.2)
    write_wav(mx, out_wav)
    return {"cues": used, "online_clips": online, "ambient": ambient, "peak": round(float(np.max(np.abs(mx))), 3)}
