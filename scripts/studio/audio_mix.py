"""Scene audio: voice + planned sound effects (+ one low ambient loop), mixed with numpy (no filter graph to go wrong)."""
from __future__ import annotations

from pathlib import Path

import numpy as np

from . import sfx
from .casting import SR, _decode, write_wav


def mix_scene(voice_wav: Path, dur: float, sfx_plan: list[dict], ambient: str | None, out_wav: Path, seed: int = 1) -> dict:
    """sfx_plan: [{cue, at (seconds), gain 0-1}]. Returns {'cues': [...], 'ambient': name|None, 'peak': float}."""
    n = int(SR * dur)
    mix = np.zeros(n, dtype=np.float32)
    v = _decode(voice_wav)
    mix[: min(n, len(v))] += v[:n] * 0.95
    used: list[str] = []
    if ambient and ambient in sfx.AMBIENT:
        a = sfx.cue_array(ambient, dur, seed)
        mix[: len(a)] += a[:n] * 0.10
        used.append(ambient)
    for i, p in enumerate(sfx_plan or []):
        cue = p.get("cue")
        if cue not in sfx.CUES or cue in sfx.AMBIENT:
            continue
        a = sfx.cue_array(cue, 1.2, seed + i)
        at = int(max(0.0, min(dur - 0.05, float(p.get("at", 0.0)))) * SR)
        seg = a[: max(0, n - at)]
        mix[at: at + len(seg)] += seg * float(min(1.0, max(0.05, p.get("gain", 0.45)))) * 0.55
        used.append(cue)
    pk = float(np.max(np.abs(mix))) if mix.size else 0.0
    if pk > 0.98:                                       # soft limit, never hard clip
        mix = np.tanh(mix * 1.2) / np.tanh(1.2)
    write_wav(mix, out_wav)
    return {"cues": used, "ambient": ambient if ambient in sfx.AMBIENT else None, "peak": round(float(np.max(np.abs(mix))), 3)}
