"""Free, offline sound effects synthesized with numpy (no paid SFX API). Cue names come from the storyboard."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000
CUES = ("whoosh", "pop", "ding", "rise", "impact", "tick")


def _env(n, a=0.01, r=0.2):
    e = np.ones(n)
    na, nr = max(1, int(a * SR)), max(1, int(r * SR))
    e[:na] = np.linspace(0, 1, na)
    e[-nr:] = np.minimum(e[-nr:], np.linspace(1, 0, nr))
    return e


def synth(cue: str, dur: float = 0.8, seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n = int(SR * dur)
    t = np.arange(n) / SR
    if cue == "whoosh":
        x = rng.standard_normal(n)
        k = np.hanning(400); x = np.convolve(x, k / k.sum(), "same")
        x = x * np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 2
    elif cue == "pop":
        x = np.sin(2 * np.pi * (500 + 900 * np.exp(-t * 40)) * t) * np.exp(-t * 28)
    elif cue == "ding":
        x = (np.sin(2 * np.pi * 1318 * t) + 0.4 * np.sin(2 * np.pi * 2637 * t)) * np.exp(-t * 4.5)
    elif cue == "rise":
        f = 200 + 900 * (t / dur) ** 2
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * (t / dur)
    elif cue == "impact":
        x = (np.sin(2 * np.pi * 55 * t) + 0.5 * rng.standard_normal(n) * np.exp(-t * 30)) * np.exp(-t * 7)
    elif cue == "tick":
        x = np.zeros(n)
        for k in range(int(dur / 0.25)):
            i = int(k * 0.25 * SR); m = min(n - i, 600)
            x[i:i + m] = np.sin(2 * np.pi * 1800 * t[:m]) * np.exp(-t[:m] * 90)
    else:
        return np.zeros(n)
    x = x * _env(n, 0.005, min(0.25, dur / 3))
    pk = float(np.max(np.abs(x))) or 1.0
    return (x / pk * 0.8).astype(np.float32)


def write_cue(cue: str, out: Path, dur: float = 0.8, seed: int = 1) -> Path | None:
    if cue not in CUES:
        return None
    x = synth(cue, dur, seed)
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return out
