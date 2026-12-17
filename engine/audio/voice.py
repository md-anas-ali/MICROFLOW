"""Narration with word timings. DUAL ENGINE: Gemini TTS (google-genai, primary) -> Edge-TTS (free, word-timed, automatic fallback)
-> ElevenLabs (only when allowed).

Gemini hits its free-tier quota or fails -> the very same text is voiced by Edge-TTS (en-US-ChristopherNeural / bn-BD-PradeepNeural ...,
see languages.py). Once Gemini has failed in a run, the remaining scenes go straight to Edge-TTS, and pipeline.record_voices re-voices
the scenes that Gemini already did, so the video never switches narrator mid-way.

  ENGINE_TTS_ORDER     comma list, default "gemini,edge,elevenlabs"
  GEMINI_TTS_MODEL     default gemini-2.5-flash-preview-tts      GEMINI_TTS_VOICE  default Kore
  EDGE_TTS_VOICE       overrides the language's Edge voice (must start with the language code)
"""
from __future__ import annotations

import asyncio
import re
import subprocess
import wave
from pathlib import Path

import numpy as np

from ..core import (PipelineError, env, http_bytes, key_failed, key_ok, log, split_keys, truthy, usable_keys, with_keys)
from ..languages import Language

SR = 48000
_FORCED: str | None = None            # set by force_provider(): every later narrate() uses only this provider
_SKIP: set[str] = set()               # providers that failed for good in this run (e.g. Gemini quota) -> not retried per scene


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
    """Gemini TTS through the official google-genai SDK. Returns [] (no word timings): narrate() spreads the words over the audio."""
    if not split_keys(env("GEMINI_API_KEY")):
        raise PipelineError("no GEMINI_API_KEY")
    try:
        from google import genai
        from google.genai import types
    except ImportError as e:
        raise PipelineError("google-genai is not installed (pip install google-genai)") from e
    model = env("GEMINI_TTS_MODEL", "gemini-2.5-flash-preview-tts")
    voice = env("GEMINI_TTS_VOICE", "Kore")
    prompt = f"Read this aloud as a warm, engaging documentary narrator, in {lang.name}, at a natural pace: {text}"
    cfg = types.GenerateContentConfig(
        response_modalities=["AUDIO"],
        speech_config=types.SpeechConfig(voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=voice))))
    last: Exception | None = None
    for key in usable_keys("GEMINI_API_KEY"):
        try:
            client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=120_000))
            resp = client.models.generate_content(model=model, contents=prompt, config=cfg)
            part = resp.candidates[0].content.parts[0].inline_data
            pcm, mime = part.data, str(part.mime_type or "")
            if not pcm or len(pcm) < 4800:
                raise PipelineError("Gemini TTS returned no audio")
            m = re.search(r"rate=(\d+)", mime)
            with wave.open(str(out), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(int(m.group(1)) if m else 24000)
                w.writeframes(pcm)
            key_ok(key)
            return []
        except Exception as e:  # noqa: BLE001 - quota (429 / RESOURCE_EXHAUSTED), bad key, 5xx, empty audio: try the next key, then give up
            last = e
            code = getattr(e, "code", None) or getattr(e, "status_code", None)
            msg = str(e).lower()
            if not isinstance(code, int):
                code = 429 if ("quota" in msg or "resource_exhausted" in msg or "rate" in msg) else 500
            key_failed(key, code)
    raise PipelineError(f"Gemini TTS failed ({type(last).__name__ if last else 'no usable key'}: {str(last)[:120]})")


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
    table = {"gemini": _gemini, "edge": _edge, "elevenlabs": _elevenlabs}
    order = [x.strip() for x in env("ENGINE_TTS_ORDER", "gemini,edge,elevenlabs").split(",") if x.strip() in table]
    chain = [("fake", _fake)] if truthy("ENGINE_FAKE_TTS") else [(n, table[n]) for n in (order or ["gemini", "edge", "elevenlabs"])]
    if _FORCED and not truthy("ENGINE_FAKE_TTS"):
        chain = [(n, f) for n, f in chain if n == _FORCED] or chain
    chain = [(n, f) for n, f in chain if n not in _SKIP] or chain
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
            log("voice", f"{name} failed ({str(e)[:100]}); switching to the next voice engine")
            if name == "gemini":
                _SKIP.add("gemini")                              # quota / outage: do not wait for it again on every scene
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


def force_provider(name: str | None) -> None:
    """Make every later narrate() use ONLY this provider (None = back to the normal chain)."""
    global _FORCED
    _FORCED = name


def reset() -> None:
    """Forget per-run state (provider skips / forced provider). Called at the start of a run and in tests."""
    global _FORCED
    _FORCED = None
    _SKIP.clear()
