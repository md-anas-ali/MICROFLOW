"""Free, offline sound effects synthesized with numpy (no paid SFX API). Cue names come from the storyboard."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000
CUES = ("whoosh", "pop", "ding", "rise", "impact", "tick", "thunder", "footsteps", "coin", "click", "heartbeat", "splash", "rain", "wind", "birds", "crowd", "water", "fire")
AMBIENT = ("rain", "wind", "birds", "crowd", "water", "fire")   # loop under the whole scene at low level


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
    elif cue == "thunder":
        x = rng.standard_normal(n); k = np.hanning(900); x = np.convolve(x, k / k.sum(), "same") * np.exp(-t * 1.6) * (1 + 0.6 * np.sin(2 * np.pi * 3 * t))
    elif cue == "footsteps":
        x = np.zeros(n)
        for k in range(int(dur / 0.42)):
            i = int(k * 0.42 * SR); m = min(n - i, 2400)
            if m > 0:
                x[i:i + m] += rng.standard_normal(m) * np.exp(-np.arange(m) / 450.0) * (0.8 if k % 2 else 1.0)
        x = np.convolve(x, np.ones(24) / 24, "same")
    elif cue == "coin":
        x = (np.sin(2 * np.pi * 1760 * t) + np.sin(2 * np.pi * 2349 * np.clip(t - 0.07, 0, None)) * (t > 0.07)) * np.exp(-t * 7)
    elif cue == "click":
        x = np.zeros(n); m = min(n, 700); x[:m] = np.sin(2 * np.pi * 2400 * t[:m]) * np.exp(-t[:m] * 220) + 0.4 * rng.standard_normal(m) * np.exp(-t[:m] * 400)
    elif cue == "heartbeat":
        x = np.zeros(n)
        for k in range(int(dur / 0.85) + 1):
            for off, g in ((0.0, 1.0), (0.22, 0.7)):
                i = int((k * 0.85 + off) * SR); m = min(n - i, 5000)
                if m > 0:
                    x[i:i + m] += np.sin(2 * np.pi * 52 * np.arange(m) / SR) * np.exp(-np.arange(m) / 900.0) * g
    elif cue == "splash":
        x = rng.standard_normal(n); k = np.hanning(120); x = np.convolve(x, k / k.sum(), "same") * np.exp(-t * 7)
    elif cue == "rain":
        x = rng.standard_normal(n); x = x - np.convolve(x, np.ones(18) / 18, "same"); x *= 0.5
    elif cue == "wind":
        x = rng.standard_normal(n); k = np.hanning(1800); x = np.convolve(x, k / k.sum(), "same") * (0.6 + 0.4 * np.sin(2 * np.pi * 0.35 * t))
    elif cue == "birds":
        x = np.zeros(n)
        for k in range(max(1, int(dur / 0.9))):
            i = int(rng.uniform(0, max(0.01, dur - 0.3)) * SR); m = min(n - i, int(0.18 * SR)); tt = np.arange(m) / SR
            if m > 0:
                x[i:i + m] += np.sin(2 * np.pi * (2600 + 1800 * np.sin(2 * np.pi * 14 * tt)) * tt) * np.hanning(m) * 0.5
    elif cue == "crowd":
        x = rng.standard_normal(n); k = np.hanning(260); x = np.convolve(x, k / k.sum(), "same") * (0.7 + 0.3 * np.sin(2 * np.pi * 0.8 * t + 1))
    elif cue == "water":
        x = rng.standard_normal(n); k = np.hanning(500); x = np.convolve(x, k / k.sum(), "same") * (0.7 + 0.3 * np.sin(2 * np.pi * 0.6 * t))
    elif cue == "fire":
        x = rng.standard_normal(n) * 0.35; pops = rng.random(n) > 0.9993; x = x * 0.3 + np.convolve(pops.astype(float), np.hanning(60), "same") * 3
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


def cue_array(cue: str, dur: float, seed: int = 1) -> "np.ndarray":
    """Samples for one cue (ambient cues fill `dur`, short cues are capped at 1.6 s)."""
    if cue not in CUES:
        return np.zeros(0, dtype=np.float32)
    return synth(cue, dur if cue in AMBIENT else min(1.6, max(0.3, dur)), seed)
