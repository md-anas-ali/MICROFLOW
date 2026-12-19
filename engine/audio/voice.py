"""Narration with word timings. DEFAULT = Edge-TTS (free, neural, precise WORD-BOUNDARY timestamps), en-US-AndrewNeural (or BrianNeural).

Pipeline per scene:  script text -> automatic SSML prosody / pause injection (dramatic breaks after ? ! ... , slower hook, keyword emphasis)
-> Edge-TTS with word boundaries -> broadcast voice chain (EQ + compression + de-ess, audio/mastering.py) -> 48 kHz mono wav.
Word timings come from Edge's WordBoundary events; when they are missing or do not match the script (other engines, odd tokenisation)
faster-whisper aligns the audio to the script (word_timestamps=True), and only when that is not installed the words are spread evenly.

  TTS_BACKEND          auto (default) | kokoro | qwen3 | edge. auto: Kokoro-82M for en/es/fr/hi/pt, Qwen3-TTS for de/ru (GPU only; or anywhere with
                       TTS_ALLOW_CPU_QWEN3=1), edge-tts for every other language (Bangla, Urdu, Arabic, Tamil, ... are not supported by either model) -
                       and edge-tts is ALWAYS the last fallback. QWEN3_REF_AUDIO + QWEN3_REF_TEXT (your own consented recording) switch Qwen3-TTS to voice cloning.
  ENGINE_TTS_ORDER     (legacy, wins when set) comma list, default "edge" (opt-in extras: "edge,gemini,elevenlabs"; Gemini needs `pip install google-genai`, it is no longer a default dependency)
  EDGE_TTS_VOICE       overrides the language's Edge voice (en-US-AndrewNeural default, en-US-BrianNeural also good; must start with the language code)
  EDGE_TTS_RATE        default +6%  (fast educational pace)      EDGE_TTS_PITCH  default -2Hz (a little darker)
  ENGINE_SSML          1 (default) = prosody / pause injection    ENGINE_VOICE_CHAIN  1 (default) = EQ + compressor on the voice
  ENGINE_WHISPER_MODEL faster-whisper model for the alignment fallback (default base)
"""
from __future__ import annotations

import asyncio
import difflib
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


_O, _C = "\ue000", "\ue001"            # private-use markers that carry our SSML tags through edge-tts' XML escaping


def ssml_prepare(text: str, keywords=(), hook: bool = False) -> str:
    """Return the narration with SSML markers (breaks + prosody). Breaks: ... 480 ms, ? 380, ! 300, . 240, , 130 - a slightly longer pause makes
    each sentence land like a trailer line. The FIRST sentence of the hook is slowed and darkened, keywords get a little emphasis (rate, pitch, volume)."""
    if not truthy("ENGINE_SSML", True) or len(text.encode()) > 3400:      # one edge chunk only: a tag must never be split across messages
        return text
    kws = [k.strip() for k in keywords if k and k.strip()]

    def tag(t: str) -> str:
        return f"{_O}{t}{_C}"
    out = text
    out = re.sub(r"(\.\.\.|…)\s*", lambda m: m.group(1) + tag("break time='480ms'/") + " ", out)
    out = re.sub(r"(?<!\.)([?؟])\s+", lambda m: m.group(1) + tag("break time='380ms'/") + " ", out)
    out = re.sub(r"([!])\s+", lambda m: m.group(1) + tag("break time='300ms'/") + " ", out)
    out = re.sub(r"(?<!\.)([.।۔])(?!\.)\s+", lambda m: m.group(1) + tag("break time='240ms'/") + " ", out)
    out = re.sub(r"([,،;:])\s+", lambda m: m.group(1) + tag("break time='130ms'/") + " ", out)
    head, rest = "", out
    if hook:                                                          # the 2-second hook: slower and lower, then a beat of silence (no nested prosody)
        m = re.match(rf"(.+?[.?!।؟])(?=\s|$|{_O})", out)
        if m:
            head = tag("prosody rate='-10%' pitch='-3Hz'") + m.group(1) + tag("/prosody") + tag("break time='320ms'/")
            rest = re.sub(rf"^{_O}break[^{_C}]*{_C}", "", out[m.end(1):])
    for k in sorted(set(kws), key=len, reverse=True)[:4]:
        new_rest = re.sub(rf"(?<![\w{_O}'])({re.escape(k)})(?![\w{_C}'])", lambda m: tag("prosody rate='-8%' pitch='+3Hz' volume='+8%'") + m.group(1) + tag("/prosody"), rest, count=1)
        if new_rest == rest and not head:
            continue
        rest = new_rest
    out = head + rest
    return out


def ssml_strip(marked: str) -> str:
    return re.sub(f"{_O}.*?{_C}", "", marked)


def _edge(text: str, out: Path, lang: Language, marked: str | None = None) -> list[dict]:
    import edge_tts
    from edge_tts import communicate as ec
    words: list[dict] = []
    marked = marked if marked is not None else text
    use_ssml = marked != text and hasattr(ec, "escape")

    def tag_escape(t: str) -> str:                                    # XML-escape the text, then turn our markers back into real tags
        from xml.sax.saxutils import escape
        return re.sub(f"{_O}(.*?){_C}", lambda m: "<" + m.group(1).replace("&amp;", "&") + ">", escape(t))

    async def go(payload: str):
        voice = env("EDGE_TTS_VOICE") or lang.voice
        if not voice.lower().startswith(lang.code + "-"):      # a voice of another language must never override the request
            voice = lang.voice
        com = edge_tts.Communicate(payload, voice, rate=env("EDGE_TTS_RATE", "+6%"), pitch=env("EDGE_TTS_PITCH", "-2Hz"), boundary="WordBoundary")
        words.clear()
        with open(out, "wb") as f:
            async for ch in com.stream():
                if ch["type"] == "audio":
                    f.write(ch["data"])
                elif ch["type"] == "WordBoundary":
                    words.append({"w": ch["text"], "start": ch["offset"] / 1e7, "end": (ch["offset"] + ch["duration"]) / 1e7})
    if use_ssml:
        orig = ec.escape
        ec.escape = tag_escape
        try:
            asyncio.run(go(marked))
        except Exception as e:  # noqa: BLE001 - SSML rejected: the plain text always works
            log("voice", f"SSML prosody rejected ({type(e).__name__}); plain text")
            ec.escape = orig
            asyncio.run(go(ssml_strip(marked)))
        finally:
            ec.escape = orig
    else:
        asyncio.run(go(ssml_strip(marked)))
    if out.stat().st_size < 1500:
        raise PipelineError("edge-tts returned too little audio")
    return words


def _gemini(text: str, out: Path, lang: Language, marked=None) -> list[dict]:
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


def _elevenlabs(text: str, out: Path, lang: Language, marked=None) -> list[dict]:
    voice = env("ELEVENLABS_VOICE_ID")
    if not (truthy("ENGINE_ALLOW_ELEVENLABS") and split_keys(env("ELEVENLABS_API_KEY")) and voice):
        raise PipelineError("ElevenLabs not enabled")
    out.write_bytes(with_keys("ELEVENLABS_API_KEY", lambda key: http_bytes(
        f"https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128", method="POST",
        headers={"xi-api-key": key, "Accept": "audio/mpeg"}, body={"text": text, "model_id": "eleven_multilingual_v2"})))
    return []


# ---------------------------------------------------------------- Stage 4: Kokoro-82M and Qwen3-TTS (open weights, Apache-2.0)
KOKORO_CODE = {"en": "a", "es": "e", "fr": "f", "hi": "h", "pt": "p"}
KOKORO_VOICE = {"a": "am_michael", "e": "em_alex", "f": "ff_siwis", "h": "hm_omega", "p": "pm_alex"}
QWEN3_LANG = {"en": "English", "es": "Spanish", "fr": "French", "de": "German", "pt": "Portuguese", "ru": "Russian"}
_KOKORO: dict = {}
_QWEN3: dict = {}


def _device() -> str:
    try:
        import torch
        return "cuda" if torch.cuda.is_available() and env("ENGINE_USE_GPU", "1").lower() not in ("0", "false", "no", "off") else "cpu"
    except ImportError:
        return "cpu"


def unload_tts() -> None:
    """Drop the cached TTS models (called by engine.runtime at the end of the TTS stage)."""
    _KOKORO.clear()
    _QWEN3.clear()


def _kokoro(text: str, out: Path, lang: Language, marked=None) -> list[dict]:
    """Kokoro-82M: fast on CPU (real time or better) and GPU. Returns [] - narrate() aligns the words with faster-whisper."""
    code = KOKORO_CODE.get(lang.code)
    if not code:
        raise PipelineError(f"Kokoro has no {lang.name} voice")
    try:
        from kokoro import KPipeline
    except ImportError as e:
        raise PipelineError("kokoro is not installed (pip install kokoro soundfile; apt install espeak-ng)") from e
    if code not in _KOKORO:
        try:
            _KOKORO[code] = KPipeline(lang_code=code, repo_id="hexgrad/Kokoro-82M", device=_device())
        except TypeError:                                              # older kokoro: no device argument
            _KOKORO[code] = KPipeline(lang_code=code, repo_id="hexgrad/Kokoro-82M")
        from .. import runtime
        runtime.register_unloader("tts", unload_tts)
    chunks = []
    for _, _, audio in _KOKORO[code](text, voice=env("KOKORO_VOICE") or KOKORO_VOICE[code], speed=float(env("KOKORO_SPEED", "1.08")), split_pattern=r"\n+"):
        if audio is not None:
            chunks.append(np.asarray(audio.detach().cpu().numpy() if hasattr(audio, "detach") else audio, dtype=np.float32))
    if not chunks:
        raise PipelineError("Kokoro returned no audio")
    write_wav(np.concatenate(chunks), out, 24000)
    return []


def _qwen3(text: str, out: Path, lang: Language, marked=None) -> list[dict]:
    """Qwen3-TTS (10 languages, 3-second voice cloning). With QWEN3_REF_AUDIO/QWEN3_REF_TEXT it clones that voice, otherwise it uses a stock speaker."""
    name = QWEN3_LANG.get(lang.code)
    if not name:
        raise PipelineError(f"Qwen3-TTS does not support {lang.name}")
    try:
        import torch
        from qwen_tts import Qwen3TTSModel
    except ImportError as e:
        raise PipelineError("qwen-tts is not installed (pip install qwen-tts)") from e
    dev = _device()
    if dev == "cpu" and not truthy("TTS_ALLOW_CPU_QWEN3"):
        raise PipelineError("Qwen3-TTS on CPU is far slower than real time (set TTS_ALLOW_CPU_QWEN3=1 to allow it)")
    ref_audio, ref_text = env("QWEN3_REF_AUDIO"), env("QWEN3_REF_TEXT")
    size = env("QWEN3_SIZE", "1.7B" if dev == "cuda" else "0.6B")
    repo = f"Qwen/Qwen3-TTS-12Hz-{size}-" + ("Base" if ref_audio else "CustomVoice")
    if repo not in _QWEN3:
        _QWEN3.clear()
        _QWEN3[repo] = Qwen3TTSModel.from_pretrained(repo, device_map="cuda:0" if dev == "cuda" else "cpu", dtype=torch.bfloat16 if dev == "cuda" else torch.float32)
        from .. import runtime
        runtime.register_unloader("tts", unload_tts)
    m = _QWEN3[repo]
    if ref_audio:
        wavs, sr = m.generate_voice_clone(text=text, language=name, ref_audio=ref_audio, ref_text=ref_text)
    else:
        speakers = list(m.get_supported_speakers())
        spk = env("QWEN3_SPEAKER") or next((x for x in speakers if x.lower() == "ryan"), speakers[0])
        wavs, sr = m.generate_custom_voice(text=text, language=name, speaker=spk, instruct=env("QWEN3_STYLE", "Energetic, clear documentary narrator, fast educational pace"))
    write_wav(np.asarray(wavs[0], dtype=np.float32), out, int(sr))
    return []


def tts_chain(lang: Language) -> list[str]:
    """Provider order for a language. edge is always present as the last entry unless the legacy ENGINE_TTS_ORDER says otherwise."""
    legacy = env("ENGINE_TTS_ORDER")
    if legacy:
        return [x.strip() for x in legacy.split(",") if x.strip()]
    from .. import config
    want = config.tts_backend()
    gpu = _device() == "cuda"
    if want == "edge":
        return ["edge"]
    if want in ("kokoro", "qwen3"):
        return [want, "edge"]
    chain = []
    if lang.code in KOKORO_CODE:
        chain.append("kokoro")
    if lang.code in QWEN3_LANG and (gpu or truthy("TTS_ALLOW_CPU_QWEN3")):
        chain.append("qwen3")
    return chain + ["edge"]


def _fake(text: str, out: Path, lang: Language, marked=None) -> list[dict]:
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


def _norm(w: str) -> str:
    return re.sub(r"[^\w]", "", w.lower())


def map_words(script_words: list[str], heard: list[dict]) -> list[dict] | None:
    """Map recognised words (faster-whisper output [{w,start,end}]) onto the SCRIPT words by sequence alignment, so captions show the script text with
    real timings. Script words with no match get times interpolated between their neighbours. None when nothing matched."""
    a, b = [_norm(w) for w in script_words], [_norm(h["w"]) for h in heard]
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    t: list[tuple[float, float] | None] = [None] * len(a)
    for i, j, n in sm.get_matching_blocks():
        for k in range(n):
            t[i + k] = (heard[j + k]["start"], heard[j + k]["end"])
    if not any(t):
        return None
    last_end = 0.0
    i = 0
    while i < len(t):
        if t[i] is not None:
            last_end = t[i][1]
            i += 1
            continue
        j = i
        while j < len(t) and t[j] is None:
            j += 1
        nxt = t[j][0] if j < len(t) else max(heard[-1]["end"], last_end)
        step = max(0.0, nxt - last_end) / (j - i)
        for k in range(i, j):
            t[k] = (last_end + step * (k - i), last_end + step * (k - i + 1))
        i = j
    return [{"w": w, "start": float(x[0]), "end": float(x[1])} for w, x in zip(script_words, t)]


_WHISPER = None


def align_words(wav: Path, script_words: list[str], lang: Language) -> list[dict] | None:
    """faster-whisper word timestamps for a finished narration wav (CPU int8, tiny cost for a 5-8 second scene). None if unavailable."""
    global _WHISPER
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return None
    try:
        if _WHISPER is None:
            _WHISPER = WhisperModel(env("ENGINE_WHISPER_MODEL", "base"), device="auto", compute_type="int8")
        segs, _ = _WHISPER.transcribe(str(wav), language=lang.code, word_timestamps=True, vad_filter=False, beam_size=1)
        heard = [{"w": w.word.strip(), "start": w.start, "end": w.end} for sg in segs for w in (sg.words or []) if w.word.strip()]
        return map_words(script_words, heard) if heard else None
    except Exception as e:  # noqa: BLE001 - model download / decode problem: the caller spreads the words evenly
        log("voice", f"faster-whisper alignment skipped ({type(e).__name__}: {str(e)[:80]})")
        return None


def narrate(text: str, out_wav: Path, lang: Language, keywords=(), hook: bool = False) -> dict:
    """-> {dur, lines:[{text,start,end,words}], source}; the wav at out_wav is 48 kHz mono, voice-mastered.
    keywords = words to emphasise (scene keywords); hook = True for the first scene (slower, darker opening sentence)."""
    raw = out_wav.with_suffix(".raw")
    table = {"gemini": _gemini, "edge": _edge, "elevenlabs": _elevenlabs, "kokoro": _kokoro, "qwen3": _qwen3}
    order = [x for x in tts_chain(lang) if x in table]
    chain = [("fake", _fake)] if truthy("ENGINE_FAKE_TTS") else [(n, table[n]) for n in (order or ["edge"])]
    if _FORCED and not truthy("ENGINE_FAKE_TTS"):
        chain = [(n, f) for n, f in chain if n == _FORCED] or chain
    chain = [(n, f) for n, f in chain if n not in _SKIP] or chain
    marked = ssml_prepare(text, keywords, hook)
    errors = []
    for name, fn in chain:
        try:
            words = fn(text, raw, lang, marked) if name == "edge" else fn(text, raw, lang)
            x = decode(raw)
            if not x.size:
                raise PipelineError("empty audio")
            break
        except Exception as e:  # noqa: BLE001 - try the next free voice
            errors.append(f"{name}: {type(e).__name__}")
            log("voice", f"{name} failed ({str(e)[:100]}); switching to the next voice engine")
            if name == "gemini":
                _SKIP.add("gemini")                              # quota / outage: do not wait for it again on every scene
            elif name in ("kokoro", "qwen3") and isinstance(e, PipelineError):
                _SKIP.add(name)                                  # missing package / unsupported language / CPU refusal: will not fix itself on the next scene
    else:
        raise PipelineError("no voice provider worked: " + ", ".join(errors))
    shown = text.split()
    if truthy("ENGINE_VOICE_CHAIN", True) and name != "fake":
        try:
            from . import mastering
            chained = out_wav.with_suffix(".vc.wav")
            mastering.voice_chain(raw, chained)
            y = decode(chained)
            if y.size and abs(len(y) - len(x)) < 0.25 * SR:      # the chain must not change the length: word timings stay valid
                x = y
            chained.unlink(missing_ok=True)
        except Exception as e:  # noqa: BLE001 - mastering is polish, never a reason to lose the narration
            log("voice", f"voice chain skipped ({type(e).__name__}: {str(e)[:80]})")
    dur = len(x) / SR
    write_wav(np.concatenate([x, np.zeros(int(SR * 0.16), dtype=np.float32)]), out_wav)
    if len(words) == len(shown):
        words = [{**w, "w": s} for w, s in zip(words, shown)]     # subtitles show the script text, with Edge's exact word boundaries
        src = name
    else:
        aligned = align_words(out_wav, shown, lang)
        words, src = (aligned, name + "+whisper") if aligned else (_even_words(shown, dur), name)
    words = [{**w, "end": min(max(w["end"], w["start"] + 0.04), dur)} for w in words]
    return {"dur": dur + 0.16, "lines": [{"text": text, "start": 0.0, "end": dur, "words": words}], "source": name, "word_source": src}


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
