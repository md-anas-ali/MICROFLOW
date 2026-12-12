"""Narration with word timings. Edge-TTS (free, timed) -> Gemini TTS (free tier) -> ElevenLabs (only when allowed)."""
from __future__ import annotations

import asyncio
import base64
import subprocess
import wave
from pathlib import Path

import numpy as np

from ..core import PipelineError, env, http_bytes, http_json, log, split_keys, truthy, with_keys
from ..languages import Language

SR = 48000
GOOGLE = "https://generativelanguage.googleapis.com/v1beta"


def decode(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True, timeout=120)
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0


def write_wav(x: np.ndarray, out: Path, rate: int = SR) -> None:
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def _edge(text: str, out: Path, lang: Language) -> list[dict]:
    import edge_tts
    words: list[dict] = []

    async def go():
        voice = env("EDGE_TTS_VOICE") or lang.voice
        if not voice.lower().startswith(lang.code + "-"):      # a voice of another language must never override the request
            voice = lang.voice
        com = edge_tts.Communicate(text, voice, rate="+3%", boundary="WordBoundary")
        with open(out, "wb") as f:
            async for ch in com.stream():
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    words.append({"w": ch["text"], "start": ch["offset"] / 1e7, "end": (ch["offset"] + ch["duration"]) / 1e7})
    asyncio.run(go())
    if out.stat().st_size < 1500:
        raise PipelineError("edge-tts returned too little audio")
    return words


def _gemini(text: str, out: Path, lang: Language) -> list[dict]:
    if not split_keys(env("GEMINI_API_KEY")):
        raise PipelineError("no GEMINI_API_KEY")

    def call(key):
        models = http_json(f"{GOOGLE}/models?pageSize=200&key={key}", timeout=20).get("models", [])
        names = sorted(m["name"].split("/", 1)[1] for m in models if "tts" in m["name"] and "flash" in m["name"] and "pro" not in m["name"])
        if not names:
            raise PipelineError("no free Gemini TTS model listed")
        body = {"contents": [{"parts": [{"text": text}]}], "generationConfig": {"responseModalities": ["AUDIO"], "speechConfig": {
            "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": env("GEMINI_TTS_VOICE", "Kore")}}}}}
        d = http_json(f"{GOOGLE}/models/{names[-1]}:generateContent?key={key}", method="POST", body=body, timeout=120)
        pcm = base64.b64decode(d["candidates"][0]["content"]["parts"][0]["inlineData"]["data"])
        with wave.open(str(out), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(pcm)
        return []
    return with_keys("GEMINI_API_KEY", call)


def _elevenlabs(text: str, out: Path, lang: Language) -> list[dict]:
    voice = env("ELEVENLABS_VOICE_ID")
    if not (truthy("ENGINE_ALLOW_ELEVENLABS") and split_keys(env("ELEVENLABS_API_KEY")) and voice):
        raise PipelineError("ElevenLabs not enabled")
    out.write_bytes(with_keys("ELEVENLABS_API_KEY", lambda key: http_bytes(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128", method="POST",
        headers={"xi-api-key": key, "Accept": "audio/mpeg"}, body={"text": text, "model_id": "eleven_multilingual_v2"})))
    return []


def _fake(text: str, out: Path, lang: Language) -> list[dict]:
    """Offline testing only (ENGINE_FAKE_TTS=1)."""
    t = np.arange(int(max(1.5, 0.33 * len(text.split())) * SR)) / SR
    write_wav((0.4 * (np.sin(2 * np.pi * 4.2 * t) > -0.2) * np.sin(2 * np.pi * 180 * t)).astype(np.float32), out)
    return []


def _even_words(words: list[str], dur: float) -> list[dict]:
    total, t, out = sum(len(w) + 1 for w in words) or 1, 0.0, []
    for w in words:
        d = dur * (len(w) + 1) / total
        out.append({"w": w, "start": t, "end": t + d})
        t += d
    return out


def narrate(text: str, out_wav: Path, lang: Language) -> dict:
    """-> {dur, lines:[{text,start,end,words}], source}; the wav at out_wav is 48 kHz mono."""
    raw = out_wav.with_suffix(".raw")
    chain = [("fake", _fake)] if truthy("ENGINE_FAKE_TTS") else [("edge", _edge), ("gemini", _gemini), ("elevenlabs", _elevenlabs)]
    errors = []
    for name, fn in chain:
        try:
            words = fn(text, raw, lang)
            x = decode(raw)
            if not x.size:
                raise PipelineError("empty audio")
            break
        except Exception as e:  # noqa: BLE001 - try the next free voice
            errors.append(f"{name}: {type(e).__name__}")
            log("voice", f"{name} failed ({str(e)[:100]})")
    else:
        raise PipelineError("no voice provider worked: " + ", ".join(errors))
    dur, shown = len(x) / SR, text.split()
    if len(words) == len(shown):
        words = [{**w, "w": s} for w, s in zip(words, shown)]     # subtitles show the script text
    else:
        words = _even_words(shown, dur)
    write_wav(np.concatenate([x, np.zeros(int(SR * 0.16), dtype=np.float32)]), out_wav)
    return {"dur": dur + 0.16, "lines": [{"text": text, "start": 0.0, "end": dur, "words": words}], "source": name}


def subtitle_chunks(lines: list[dict], max_words: int = 6) -> list[dict]:
    out = []
    for ln in lines:
        for i in range(0, len(ln["words"]), max_words):
            part = ln["words"][i:i + max_words]
            out.append({"start": part[0]["start"], "end": part[-1]["end"] + 0.05, "words": part})
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], b["start"])
    return out
