"""Studio mastering: join scenes, procedural dark-ambient BGM (synth_bgm), voice EQ + compression (voice_chain), sidechain-style auto-ducking of the
music under speech, loudness-normalise to -14 LUFS (two-pass loudnorm), mux."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import wave
from pathlib import Path

import numpy as np

from ..core import PipelineError, env


def run(cmd, timeout: int = 900, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if check and r.returncode != 0:
        raise PipelineError(f"{cmd[0]} failed: {r.stderr[-400:]}")
    return r


def concat_segments(segs: list[Path], out: Path) -> None:
    lst = out.with_suffix(".concat.txt")
    lst.write_text("".join(f"file '{p.as_posix()}'\n" for p in segs), encoding="utf-8")
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(lst),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p", "-r", "30",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-movflags", "+faststart", str(out)])


def voice_chain(src: Path, dst: Path) -> Path:
    """Broadcast voice EQ + compression. Same length in and out (word timings stay valid), mono/48 kHz wav out.
    ffmpeg chain (default): 80 Hz high-pass -> -2.5 dB mud cut @220 Hz -> +3 dB presence @3.2 kHz -> +1.5 dB air @9 kHz -> de-esser ->
    3.5:1 compressor with make-up gain -> brickwall limiter. ENGINE_VOICE_CHAIN_TOOL=sox uses the equivalent SoX chain when sox is installed."""
    if env("ENGINE_VOICE_CHAIN_TOOL", "ffmpeg").lower() == "sox" and shutil.which("sox"):
        r = run(["sox", str(src), "-r", "48000", "-c", "1", str(dst), "highpass", "80", "equalizer", "220", "1q", "-2.5", "equalizer", "3200", "1.2q", "3",
                 "equalizer", "9000", "0.7q", "1.5", "compand", "0.006,0.14", "6:-70,-60,-40,-30,-20,-12,0,-6", "3", "-80", "0.1", "gain", "-n", "-1"], check=False)
        if r.returncode == 0 and dst.exists() and dst.stat().st_size > 1000:
            return dst
    af = ("highpass=f=80,equalizer=f=220:t=q:w=1.0:g=-2.5,equalizer=f=3200:t=q:w=1.2:g=3,equalizer=f=9000:t=q:w=0.7:g=1.5,"
          "deesser=i=0.3:m=0.5:f=0.5,acompressor=threshold=0.125:ratio=3.5:attack=6:release=140:makeup=2.5,alimiter=limit=0.9:attack=3:release=40")
    run(["ffmpeg", "-y", "-v", "error", "-i", str(src), "-af", af, "-ac", "1", "-ar", "48000", "-c:a", "pcm_s16le", str(dst)], timeout=120)
    return dst


def _pad(t, f, det, harmonics=6, lfo=None):
    """Dark detuned saw-ish pad: sum of harmonics 1/k, the upper ones breathe with a slow LFO (a filter that opens and closes)."""
    y = 0.0
    for k in range(1, harmonics + 1):
        g = 1.0 / k ** 1.3
        if lfo is not None and k > 2:
            g = g * (0.35 + 0.65 * lfo)
        y = y + g * np.sin(2 * np.pi * (f + det) * k * t)
    return y


def synth_bgm(dur: float, out: Path, bpm: float = 62.0, seed: int = 7) -> None:
    """Procedural dark ambient / suspense bed, stereo 48 kHz: breathing minor-second drone, a ducked sub-bass pulse on every beat, a slow noise
    riser that builds and drops every 8 bars, a faint high shimmer and an airy noise floor. No samples, no network, loops cleanly (fades at both ends)."""
    sr = 48000
    n = int(sr * max(1.0, dur))
    t = np.arange(n, dtype=np.float64) / sr
    rng = np.random.default_rng(seed)
    beat = 60.0 / bpm
    lfo = 0.5 + 0.5 * np.sin(2 * np.pi * t / 11.0)                                       # 11 s filter breathing
    lfo2 = 0.5 + 0.5 * np.sin(2 * np.pi * t / 17.0 + 1.1)
    root = 55.0                                                                           # A1
    chans = []
    for side, det in ((0, -0.18), (1, 0.18)):                                             # slight detune per channel = stereo width
        drone = (_pad(t, root, det, 7, lfo) * 0.30 + _pad(t, root * 1.0595 * 2, det * 1.7, 5, lfo2) * 0.10       # A1 + Bb2: the minor-second tension
                 + _pad(t, root * 1.5, -det, 4, lfo) * 0.12 + _pad(t, root * 3.0, det * 2, 3, lfo2) * 0.05)    # fifth + octave-fifth
        chans.append(drone)
    # sub pulse: sine 55 Hz on each beat with a fast attack / long decay, every 4th beat louder (the "heartbeat" of the bed)
    ph = np.mod(t, beat)
    idx = (t // beat).astype(int)
    accent = np.where(idx % 4 == 0, 1.0, 0.62)
    pulse = np.sin(2 * np.pi * root * t) * np.exp(-ph * 4.2) * (1 - np.exp(-ph * 260)) * accent * 0.55
    pulse += np.sin(2 * np.pi * root * 2 * t) * np.exp(-ph * 9) * 0.08 * accent
    duck = 1.0 - 0.55 * np.exp(-ph * 5.0) * (1 - np.exp(-ph * 90))                       # the pad ducks on every pulse (sidechain pump)
    # riser: smoothed noise, volume + brightness swell over 8 bars, cut at the bar line (build / release feeling)
    bar8 = beat * 32
    rp = np.mod(t, bar8) / bar8
    noise = rng.standard_normal(n)
    k = 400
    smooth = np.convolve(noise, np.ones(k) / k, "same")
    bright = noise - np.convolve(noise, np.ones(40) / 40, "same")
    riser = (smooth * 4.0 * (1 - rp) + bright * 0.5 * rp) * (rp ** 2.2) * 0.35
    riser = riser * (1 - np.exp(-np.mod(t, bar8) * 3))
    shimmer = (np.sin(2 * np.pi * 1760 * t) * 0.5 + np.sin(2 * np.pi * 2637 * t + 1.3) * 0.3) * (0.5 + 0.5 * np.sin(2 * np.pi * t / 5.3)) * 0.010
    air = np.convolve(rng.standard_normal(n), np.ones(6) / 6, "same") * 0.012
    out_ch = []
    for i, d in enumerate(chans):
        x = d * duck + pulse * 0.9 + riser * (0.9 if i == 0 else 1.0) + shimmer * (1.0 if i == 0 else -1.0) + air * (0.8 if i else 1.0)
        out_ch.append(x)
    # width: 18 ms Haas delay on the right channel
    dl = int(0.018 * sr)
    out_ch[1] = np.concatenate([np.zeros(dl), out_ch[1][:-dl]]) if dl < n else out_ch[1]
    st = np.stack(out_ch, axis=1)
    st = np.tanh(st * 1.4) / np.tanh(1.4)                                                 # gentle glue / saturation
    st /= max(1e-6, float(np.max(np.abs(st))))
    st *= 0.7
    fade = min(int(0.5 * sr), n // 4)
    st[:fade] *= np.linspace(0, 1, fade)[:, None]
    st[-fade:] *= np.linspace(1, 0, fade)[:, None]
    with wave.open(str(out), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((st * 32767).astype("<i2").tobytes())


def mix_and_normalize(joined: Path, bgm: Path, dur: float, out_m4a: Path) -> None:
    """Studio master: BGM is EQ'd to leave room for speech (35 Hz high-pass, 11 kHz low-pass, -3 dB scoop at 2 kHz) and sidechain-ducked by the
    dialogue stem (fast 20 ms attack, 650 ms release = smooth dip and recovery), then glue compression + limiter, then two-pass loudnorm to -14 LUFS."""
    pre = out_m4a.with_name("mix_pre.wav")
    run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(bgm), "-filter_complex",
         "[0:a]aresample=48000,aformat=channel_layouts=stereo,asplit=2[v][vk];"
         f"[1:a]aresample=48000,aformat=channel_layouts=stereo,highpass=f=35,lowpass=f=11000,equalizer=f=2000:t=q:w=0.8:g=-3,volume=0.55,atrim=0:{dur:.3f}[bgm];"
         "[bgm][vk]sidechaincompress=threshold=0.015:ratio=10:attack=20:release=650:makeup=1:knee=4[duck];"
         "[v][duck]amix=inputs=2:duration=first:normalize=0,acompressor=threshold=0.3:ratio=2:attack=20:release=250:makeup=1,alimiter=limit=0.95[m]",
         "-map", "[m]", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(pre)], timeout=900)
    # pass 1: measure
    r = run(["ffmpeg", "-hide_banner", "-i", str(pre), "-af",
             "loudnorm=I=-14:TP=-1.5:LRA=11:print_format=json", "-f", "null", "-"], check=False)
    blobs = re.findall(r"\{[^{}]*\"input_i\"[^{}]*\}", r.stderr, re.S)
    if not blobs:
        raise PipelineError("loudnorm measurement produced no output")
    m = json.loads(blobs[-1])
    # pass 2: apply with measured values
    af = (f"loudnorm=I=-14:TP=-1.5:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
          f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:"
          f"offset={m['target_offset']}:linear=true")
    run(["ffmpeg", "-y", "-i", str(pre), "-af", af, "-ar", "48000", "-c:a", "aac", "-b:a", "192k", str(out_m4a)])


def mux_final(video: Path, audio: Path, out: Path) -> None:
    run(["ffmpeg", "-y", "-i", str(video), "-i", str(audio), "-map", "0:v:0", "-map", "1:a:0",
         "-c:v", "copy", "-c:a", "copy", "-shortest", "-movflags", "+faststart", str(out)])
