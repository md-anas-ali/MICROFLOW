"""Voice: free providers only. Order: Gemini TTS (free tier) -> edge-tts (free, bn-BD, gives word timings)
-> ElevenLabs ONLY when STUDIO_ALLOW_ELEVENLABS=1 (its free tier is small and has licence limits).
Also computes a per-frame loudness envelope used for lip-sync."""
from __future__ import annotations

import asyncio
import base64
import subprocess
import wave
from pathlib import Path

import numpy as np

from .common import PipelineError, env, http_json, log, split_keys, truthy, with_keys


def _pcm_to_wav(pcm: bytes, out: Path, rate=24000):
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(pcm)


def tts_gemini(text: str, out: Path) -> dict:
    if not split_keys(env("GEMINI_API_KEY")):
        raise PipelineError("no GEMINI_API_KEY")
    return with_keys("GEMINI_API_KEY", lambda key: _tts_gemini_with(key, text, out))


def _tts_gemini_with(key: str, text: str, out: Path) -> dict:
    models = http_json("https://generativelanguage.googleapis.com/v1beta/models?pageSize=200&key=" + key, timeout=20).get("models", [])
    cands = sorted(m["name"].split("/", 1)[1] for m in models
                   if "tts" in m["name"] and "flash" in m["name"] and "pro" not in m["name"]
                   and "generateContent" in (m.get("supportedGenerationMethods") or []))
    if not cands:
        raise PipelineError("no free Gemini TTS model listed")
    body = {"contents": [{"parts": [{"text": text}]}],
            "generationConfig": {"responseModalities": ["AUDIO"],
                                 "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": env("GEMINI_TTS_VOICE", "Kore")}}}}}
    d = http_json(f"https://generativelanguage.googleapis.com/v1beta/models/{cands[-1]}:generateContent?key={key}",
                  method="POST", body=body, timeout=120)
    pcm = base64.b64decode(d["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
    if len(pcm) < 8000:
        raise PipelineError("Gemini TTS returned too little audio")
    _pcm_to_wav(pcm, out)
    return {"source": f"gemini-tts/{cands[-1]}", "words": []}


def tts_edge(text: str, out: Path) -> dict:
    import edge_tts
    words: list[dict] = []

    async def go():
        com = edge_tts.Communicate(text, env("EDGE_TTS_VOICE", "bn-BD-PradeepNeural"), rate="+3%", boundary="WordBoundary")
        with open(out, "wb") as f:
            async for ch in com.stream():
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    words.append({"t": ch["offset"] / 1e7, "d": ch["duration"] / 1e7, "w": ch["text"]})
    asyncio.run(go())
    if out.stat().st_size < 1500:
        raise PipelineError("edge-tts returned too little audio")
    return {"source": "edge-tts", "words": words}


def tts_elevenlabs(text: str, out: Path) -> dict:
    from .common import http_bytes
    voice = env("ELEVENLABS_VOICE_ID")
    if not (truthy("STUDIO_ALLOW_ELEVENLABS") and split_keys(env("ELEVENLABS_API_KEY")) and voice):
        raise PipelineError("ElevenLabs not enabled")
    data = with_keys("ELEVENLABS_API_KEY", lambda key: http_bytes(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128", method="POST",
        headers={"xi-api-key": key, "Accept": "audio/mpeg"},
        body={"text": text, "model_id": env("ELEVENLABS_MODEL", "eleven_multilingual_v2")}))
    out.write_bytes(data)
    return {"source": "elevenlabs(free-tier)", "words": []}


def tts_fake(text: str, out: Path) -> dict:
    """OFFLINE TEST ONLY (STUDIO_FAKE_TTS=1): speech-like syllable bursts, duration follows the word count."""
    dur = max(1.5, 0.33 * len(text.split()))
    sr = 24000
    t = np.arange(int(dur * sr)) / sr
    syl = (np.sin(2 * np.pi * 4.2 * t) > -0.2).astype(float)
    x = 0.4 * syl * (np.sin(2 * np.pi * 180 * t) + 0.5 * np.sin(2 * np.pi * 360 * t))
    _pcm_to_wav((x * 12000).astype("<i2").tobytes(), out, sr)
    return {"source": "fake-test-tts", "words": []}


def make_voice(text: str, out: Path) -> dict:
    chain = [("fake", tts_fake)] if truthy("STUDIO_FAKE_TTS") else [("gemini", tts_gemini), ("edge", tts_edge), ("elevenlabs", tts_elevenlabs)]
    errs = []
    for name, fn in chain:
        try:
            r = fn(text, out)
            return r
        except Exception as e:  # noqa: BLE001
            errs.append(f"{name}: {type(e).__name__}")
            log("voice", f"{name} failed ({str(e)[:100]}); trying next voice provider")
    raise PipelineError("no free voice provider worked: " + ", ".join(errs))


def envelope(audio: Path, fps=30) -> list[float]:
    """Per-video-frame voice loudness 0..1 (RMS of the decoded audio, smoothed) for lip-sync."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(audio), "-ac", "1", "-ar", "16000", "-f", "s16le", "-"],
                       capture_output=True, timeout=120)
    x = np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0
    if x.size == 0:
        return []
    hop = 16000 // fps
    n = x.size // hop
    rms = np.sqrt((x[: n * hop].reshape(n, hop) ** 2).mean(axis=1))
    peak = float(np.percentile(rms, 95)) or 1.0
    e = np.clip(rms / peak, 0, 1)
    e = np.convolve(e, np.array([0.25, 0.5, 0.25]), "same")
    return [round(float(v), 3) for v in e]
