"""Free, offline sound effects synthesized with numpy (no paid SFX API). Cue names come from the storyboard.

Foley set for the Zack-style shorts: bass_drop (hook hit: riser into a sub drop), heartbeat (lub-dub with a low-passed body), mechanical_click
(ratchet / latch with a resonant ring), fluid_whoosh (wet band-swept noise with bubbles), air_whoosh (airy filtered sweep), servo, xray_scan."""
from __future__ import annotations

import wave
from pathlib import Path

import numpy as np

SR = 48000
CUES = ("whoosh", "pop", "ding", "rise", "impact", "tick", "thunder", "footsteps", "coin", "click", "heartbeat", "splash", "rain", "wind", "birds", "crowd", "water", "fire",
        "bass_drop", "mechanical_click", "fluid_whoosh", "air_whoosh", "servo", "xray_scan")
DURATIONS = {"bass_drop": 2.0, "heartbeat": 3.2, "mechanical_click": 0.9, "fluid_whoosh": 1.0, "air_whoosh": 0.9, "servo": 1.2, "xray_scan": 1.4}   # default cue length (s)
AMBIENT = ("rain", "wind", "birds", "crowd", "water", "fire")   # loop under the whole scene at low level


def _env(n, a=0.01, r=0.2):
    e = np.ones(n)
    na, nr = max(1, int(a * SR)), max(1, int(r * SR))
    e[:na] = np.linspace(0, 1, na)
    e[-nr:] = np.minimum(e[-nr:], np.linspace(1, 0, nr))
    return e


def _lp(x: np.ndarray, k: int) -> np.ndarray:
    """cheap moving-average low-pass (k samples)"""
    return np.convolve(x, np.ones(max(1, k)) / max(1, k), "same")


def _bandsweep(x: np.ndarray, t: np.ndarray, f0: float, f1: float) -> np.ndarray:
    """noise filtered around a centre frequency that glides f0 -> f1 (state-variable-ish via block FFT-free one-pole pair)."""
    n = len(x)
    f = f0 + (f1 - f0) * (t / max(t[-1], 1e-6))
    a = np.clip(2 * np.pi * f / SR, 0.001, 0.9)
    y, lo, bp = np.zeros(n), 0.0, 0.0
    q = 0.35
    for i in range(n):                                          # 2-pole resonant band-pass; python loop is fine for < 2 s of audio
        hp = x[i] - lo - q * bp
        bp += a[i] * hp
        lo += a[i] * bp
        y[i] = bp
    return y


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
    elif cue == "heartbeat":                                          # lub-dub: two sub thumps (pitch drops) + a soft low-passed thud, 72 bpm
        x = np.zeros(n)
        for k in range(int(dur / 0.83) + 1):
            for off, g, f0 in ((0.0, 1.0, 62), (0.25, 0.72, 54)):
                i = int((k * 0.83 + off) * SR); m = min(n - i, 7000)
                if m > 0:
                    tt = np.arange(m) / SR
                    thump = np.sin(2 * np.pi * np.cumsum(f0 * (1 + 0.5 * np.exp(-tt * 30))) / SR) * np.exp(-tt * 16)
                    thud = _lp(rng.standard_normal(m), 80) * np.exp(-tt * 40) * 2.0
                    x[i:i + m] += (thump + 0.4 * thud) * g
    elif cue == "bass_drop":                                         # hook hit: 0.55 s riser + sub drop 120 -> 32 Hz + noise tail
        rt = min(0.55, dur * 0.3)
        r = t < rt
        f = np.where(r, 180 + 900 * (t / rt) ** 2, 0)
        riser = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.where(r, (t / rt) ** 1.5, 0) * 0.35 + rng.standard_normal(n) * np.where(r, (t / rt) ** 2, 0) * 0.08
        td = np.clip(t - rt, 0, None)
        fd = 32 + 90 * np.exp(-td * 9)
        drop = np.where(t >= rt, np.tanh(2.2 * np.sin(2 * np.pi * np.cumsum(fd) / SR)) * np.exp(-td * 2.1), 0)
        tail = np.where(t >= rt, _lp(rng.standard_normal(n), 60) * np.exp(-td * 5) * 1.5, 0)
        x = riser + drop + tail
    elif cue == "mechanical_click":                                   # latch + two ratchet ticks with a metallic ring
        x = np.zeros(n)
        for off, g, fr in ((0.0, 1.0, 2100), (0.11, 0.7, 2600), (0.2, 0.55, 3100)):
            i = int(off * SR); m = min(n - i, int(0.12 * SR))
            if m > 0:
                tt = np.arange(m) / SR
                x[i:i + m] += g * (np.sin(2 * np.pi * fr * tt) * np.exp(-tt * 160) + 0.5 * np.sin(2 * np.pi * fr * 2.76 * tt) * np.exp(-tt * 260)
                                   + 0.5 * rng.standard_normal(m) * np.exp(-tt * 500))
        j = int(0.28 * SR); m = min(n - j, int(0.4 * SR))
        if m > 0:
            tt = np.arange(m) / SR
            x[j:j + m] += 0.3 * np.sin(2 * np.pi * 420 * tt) * np.exp(-tt * 18)         # body thunk of the housing
    elif cue == "fluid_whoosh":                                       # wet sweep + bubbles
        base = _bandsweep(rng.standard_normal(n), t, 350, 1900)
        base = base / (np.max(np.abs(base)) or 1.0)
        x = base * np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 1.5
        for _ in range(7):
            i = int(rng.uniform(0.1, 0.9) * n); m = min(n - i, int(0.06 * SR)); tt = np.arange(max(m, 0)) / SR
            if m > 0:
                x[i:i + m] += 0.25 * np.sin(2 * np.pi * (600 + rng.uniform(300, 900) + 5000 * tt) * tt) * np.exp(-tt * 70)
    elif cue == "air_whoosh":                                         # airy high sweep
        base = _bandsweep(rng.standard_normal(n), t, 900, 5200)
        base = base / (np.max(np.abs(base)) or 1.0)
        x = base * np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 2 + 0.15 * _lp(rng.standard_normal(n), 14) * np.sin(np.pi * np.clip(t / dur, 0, 1)) ** 2
    elif cue == "servo":
        f = 180 + 260 * np.sin(np.pi * np.clip(t / dur, 0, 1))
        x = (np.sign(np.sin(2 * np.pi * np.cumsum(f) / SR)) * 0.25 + np.sin(2 * np.pi * np.cumsum(f * 2.01) / SR) * 0.2) * np.sin(np.pi * np.clip(t / dur, 0, 1))
        x = _lp(x, 3) + 0.05 * rng.standard_normal(n) * np.sin(np.pi * np.clip(t / dur, 0, 1))
    elif cue == "xray_scan":                                          # rising scanner tone with tremolo + a soft blip at the end
        f = 400 + 2400 * (t / dur) ** 1.4
        x = np.sin(2 * np.pi * np.cumsum(f) / SR) * (0.6 + 0.4 * np.sin(2 * np.pi * 22 * t)) * (t / dur) ** 0.7
        i = int(0.85 * n)
        x[i:] += np.sin(2 * np.pi * 1760 * t[:n - i]) * np.exp(-t[:n - i] * 14) * 0.8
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
    if cue in DURATIONS:
        return synth(cue, DURATIONS[cue], seed)
    return synth(cue, dur if cue in AMBIENT else min(1.6, max(0.3, dur)), seed)
