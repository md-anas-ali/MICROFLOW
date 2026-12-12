"""Per-character Bangla voices (Edge-TTS, free) + the dialogue timeline of one scene.

Edge-TTS has only 4 Bangla voices; characters get a distinct (voice, pitch, rate) combination so no two principal
characters sound the same. The narrator is a fifth 'character'."""
from __future__ import annotations

import asyncio
import subprocess
import wave
from pathlib import Path

import numpy as np

from . import voice as V
from .common import PipelineError, env, log, truthy

VOICES = {"bn-BD-PradeepNeural": "m", "bn-BD-NabanitaNeural": "f", "bn-IN-BashkarNeural": "m", "bn-IN-TanishaaNeural": "f"}
SR = 48000
GAP = 0.16


def _profile(tags: set[str]) -> tuple[str, int, int]:
    """(voice, pitch Hz, rate %) from character tags."""
    child = bool(tags & {"child", "boy", "girl", "young"}) and bool(tags & {"child", "boy", "girl"})
    elder = bool(tags & {"old", "elder"})
    female = bool(tags & {"woman", "girl", "mother", "female", "hijab"})
    if female:
        base = "bn-IN-TanishaaNeural" if (elder or "teacher" in tags) else "bn-BD-NabanitaNeural"
        return base, (-8 if elder else 24 if child else 0), (-6 if elder else 5 if child else 0)
    base = "bn-IN-BashkarNeural" if not elder else "bn-BD-PradeepNeural"
    return base, (-12 if elder else 30 if child else 0), (-8 if elder else 6 if child else 0)


def cast_voices(cast: list[dict]) -> dict[str, dict]:
    """cast: [{id, tags:[...]}]  ->  {id: {voice,pitch,rate}}  (+ 'narrator')."""
    out = {"narrator": {"voice": env("EDGE_TTS_VOICE", "bn-BD-PradeepNeural"), "pitch": 0, "rate": 3}}
    seen = {(out["narrator"]["voice"], 0, 3)}
    for c in cast:
        v, p, r = _profile(set(c.get("tags", [])))
        while (v, p, r) in seen:
            p += 6 if p >= 0 else -6                              # keep distinct from every other character
        seen.add((v, p, r))
        out[c["id"]] = {"voice": v, "pitch": p, "rate": r}
    return out


def _edge(text: str, out: Path, vc: dict) -> list[dict]:
    import edge_tts
    words: list[dict] = []

    async def go():
        com = edge_tts.Communicate(text, vc["voice"], rate=f"{vc['rate']:+d}%", pitch=f"{vc['pitch']:+d}Hz", boundary="WordBoundary")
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


def _decode(path: Path) -> np.ndarray:
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"], capture_output=True, timeout=120)
    return np.frombuffer(r.stdout, dtype="<i2").astype(np.float32) / 32768.0


def write_wav(x: np.ndarray, out: Path) -> None:
    with wave.open(str(out), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())


def speak_line(text: str, who: str, voices: dict[str, dict], tmp: Path) -> tuple[np.ndarray, list[dict], str]:
    """-> (samples @48k, word timings relative to line start, source label)."""
    vc = voices.get(who) or voices["narrator"]
    if truthy("STUDIO_FAKE_TTS"):
        V.tts_fake(text, tmp)
        x = _decode(tmp)
        return x, [], "fake"
    try:
        words = _edge(text, tmp, vc)
        return _decode(tmp), words, f"edge/{vc['voice']}{vc['pitch']:+d}"
    except Exception as e:  # noqa: BLE001 - any other free voice is better than no voice
        log("voice", f"edge voice for {who} failed ({type(e).__name__}: {str(e)[:80]}); default voice chain")
        info = V.make_voice(text, tmp)
        return _decode(tmp), info.get("words") and [{"w": w["w"], "start": w["t"], "end": w["t"] + w["d"]} for w in info["words"]] or [], info["source"]


def _even_words(text: str, dur: float) -> list[dict]:
    ws = text.split()
    if not ws:
        return []
    tot = sum(len(w) + 1 for w in ws)
    t, out = 0.0, []
    for w in ws:
        d = dur * (len(w) + 1) / tot
        out.append({"w": w, "start": t, "end": t + d})
        t += d
    return out


def make_scene_voice(lines: list[dict], voices: dict[str, dict], out_wav: Path, tmp: Path) -> dict:
    """lines: [{speaker ('narrator' or cast id), text, say}] -> concatenated wav + timeline.
    Returns {dur, lines:[{speaker,text,start,end,words:[{w,start,end}]}], sources:[...]}"""
    chunks, tl, t, srcs = [], [], 0.0, []
    for i, ln in enumerate(lines):
        x, words, src = speak_line(ln.get("say") or ln["text"], ln["speaker"], voices, tmp.with_name(tmp.stem + f"_{i}" + tmp.suffix))
        d = len(x) / SR
        if not words or abs(words[-1]["end"] - d) > d * 0.6:       # missing or implausible timings -> spread evenly
            words = _even_words(ln["text"], d)
        # subtitle words come from the DISPLAY text (not the respelled 'say' text) so they never show TTS hacks
        shown = ln["text"].split()
        if len(shown) != len(words) and shown:
            words = _even_words(ln["text"], d)
        else:
            for w, s in zip(words, shown):
                w["w"] = s
        tl.append({"speaker": ln["speaker"], "text": ln["text"], "start": round(t, 3), "end": round(t + d, 3),
                   "words": [{"w": w["w"], "start": round(t + w["start"], 3), "end": round(t + w["end"], 3)} for w in words]})
        chunks += [x, np.zeros(int(SR * GAP), dtype=np.float32)]
        t += d + GAP
        srcs.append(src)
    x = np.concatenate(chunks) if chunks else np.zeros(SR, dtype=np.float32)
    write_wav(x, out_wav)
    return {"dur": len(x) / SR, "lines": tl, "sources": srcs}


def subtitle_chunks(timeline: list[dict], max_words: int = 6) -> list[dict]:
    """Bottom subtitles: <= max_words per chunk, each word with its own timing (for the active-word highlight)."""
    out = []
    for ln in timeline:
        ws = ln["words"]
        for i in range(0, len(ws), max_words):
            part = ws[i:i + max_words]
            out.append({"start": part[0]["start"], "end": part[-1]["end"] + 0.05, "words": part, "speaker": ln["speaker"]})
    for a, b in zip(out, out[1:]):                      # never overlap the next chunk
        a["end"] = min(a["end"], b["start"])
    return out
