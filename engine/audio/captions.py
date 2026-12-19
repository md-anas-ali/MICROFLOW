"""Stage 6a: word-level captions. Faster-Whisper transcribes the MASTERED audio (so the timing matches what the viewer hears, including the SFX
ducking and any speed change), the words are grouped into 1-3 word pops and written as

  captions.srt   plain SubRip (YouTube / Instagram / any player)
  captions.ass   styled karaoke captions (big bold, the active word highlighted) that FFmpeg's libass filter can burn into the picture

ENGINE_CAPTIONS_BURN = overlay (default: the per-scene Zack captions drawn by render/overlay.py stay; .srt/.ass are written as sidecars)
                     | ass     (overlay captions are switched off and captions.ass is burned into the final video with FFmpeg)
                     | off     (sidecars only, no burn)
If Faster-Whisper is not installed (or fails) the TTS word timings that the pipeline already has are used, so captions never block a render.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from ..core import PipelineError, env, log, truthy


# ------------------------------------------------------------------ words
def transcribe(media: Path, lang_code: str, model: str = "base", device: str = "cpu", compute_type: str = "int8") -> list[dict]:
    """[{w, start, end}] from the audio track of `media` (word timestamps + VAD). Raises PipelineError when faster-whisper is unavailable."""
    try:
        from faster_whisper import WhisperModel
    except ImportError as e:
        raise PipelineError("faster-whisper is not installed") from e
    m = WhisperModel(model, device=device, compute_type=compute_type)
    try:
        segs, _ = m.transcribe(str(media), language=lang_code if lang_code and lang_code != "auto" else None, word_timestamps=True, vad_filter=True, beam_size=1)
        words = [{"w": w.word.strip(), "start": float(w.start), "end": float(w.end)} for s in segs for w in (s.words or []) if w.word.strip()]
    finally:
        del m
    if not words:
        raise PipelineError("whisper found no words")
    return words


def words_from_scenes(scene_words: list[list[dict]], offsets: list[float]) -> list[dict]:
    """Fallback: the per-scene TTS word timings shifted by each scene's start time in the final video."""
    out = []
    for ws, off in zip(scene_words, offsets):
        for w in ws or []:
            out.append({"w": str(w.get("w") or w.get("word", "")).strip(), "start": off + float(w["start"]), "end": off + float(w["end"])})
    return [w for w in out if w["w"]]


def group(words: list[dict], max_words: int = 3, max_chars: int = 24, gap: float = 0.45) -> list[dict]:
    """Words -> caption chunks [{start, end, words:[...]}]. A new chunk starts on a long pause, after sentence-ending punctuation, or at the size limit."""
    chunks, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or sum(len(x["w"]) + 1 for x in cur) + len(w["w"]) > max_chars or w["start"] - cur[-1]["end"] > gap or re.search(r"[.!?…।]$", cur[-1]["w"])):
            chunks.append(cur)
            cur = []
        cur.append(w)
    if cur:
        chunks.append(cur)
    out = []
    for i, c in enumerate(chunks):
        end = c[-1]["end"]
        if i + 1 < len(chunks):
            end = min(max(end, c[-1]["end"]), chunks[i + 1][0]["start"])          # never overlap the next caption
        out.append({"start": c[0]["start"], "end": max(end, c[0]["start"] + 0.2), "words": c})
    return out


# ------------------------------------------------------------------ files
def _ts_srt(t: float) -> str:
    ms = int(round(t * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def _ts_ass(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000:d}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def write_srt(chunks: list[dict], path: Path) -> Path:
    rows = [f"{i}\n{_ts_srt(c['start'])} --> {_ts_srt(c['end'])}\n{' '.join(w['w'] for w in c['words'])}\n" for i, c in enumerate(chunks, 1)]
    path.write_text("\n".join(rows), encoding="utf-8")
    return path


def write_ass(chunks: list[dict], path: Path, W: int = 1080, H: int = 1920, font: str = "DejaVu Sans", upper: bool = True) -> Path:
    """Karaoke ASS: each word is highlighted (SecondaryColour -> PrimaryColour) for exactly its spoken duration (\\kf)."""
    size, margin = int(H * 0.058), int(H * 0.20)
    head = (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
            f"[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            f"ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Pop,{font},{size},&H0000E6FF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,{max(3, size // 12)},2,2,{int(W * 0.06)},{int(W * 0.06)},{margin},1\n\n"
            f"[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    lines = []
    for c in chunks:
        parts = []
        for k, w in enumerate(c["words"]):
            nxt = c["words"][k + 1]["start"] if k + 1 < len(c["words"]) else c["end"]
            cs = max(1, int(round((min(nxt, c["end"]) - w["start"]) * 100)))
            txt = w["w"].upper() if upper else w["w"]
            parts.append(f"{{\\kf{cs}}}{txt.replace('{', '(').replace('}', ')')}")
        lines.append(f"Dialogue: 0,{_ts_ass(c['start'])},{_ts_ass(c['end'])},Pop,,0,0,0,,{{\\fad(40,40)}}{' '.join(parts)}")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")
    return path


def ass_supported() -> bool:
    if not shutil.which("ffmpeg"):
        return False
    r = subprocess.run(["ffmpeg", "-hide_banner", "-filters"], capture_output=True, text=True, timeout=30)
    return " ass " in r.stdout


def burn_ass(video: Path, ass: Path, out: Path) -> Path:
    """FFmpeg libass burn-in; audio is stream-copied."""
    fonts = env("ENGINE_FONTS_DIR")
    esc = str(ass).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
    vf = f"ass='{esc}'" + (f":fontsdir='{fonts}'" if fonts else "")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", vf, "-c:v", "libx264", "-crf", "18", "-preset", "medium", "-pix_fmt", "yuv420p", "-c:a", "copy",
                        "-movflags", "+faststart", str(out)], capture_output=True, text=True, timeout=1200)
    if r.returncode != 0 or not out.exists():
        raise PipelineError("caption burn-in failed: " + (r.stderr or "")[-200:])
    return out


# ------------------------------------------------------------------ orchestration
def make(final: Path, out_dir: Path, lang_code: str, W: int, H: int, fallback_words: list[dict], plan: dict | None = None) -> dict:
    """Write captions.srt + captions.ass next to the video. -> {"words", "source", "srt", "ass"}; never raises (captions are never worth a failed render)."""
    from .. import config
    info = {"source": "none", "words": 0, "srt": "", "ass": ""}
    if config.caption_backend() == "off":
        return info
    words, source = [], ""
    wh = (plan or {}).get("whisper") or {"model": env("ENGINE_WHISPER_MODEL", "base"), "device": "cpu", "compute_type": "int8"}
    if config.caption_backend() in ("auto", "whisper"):
        try:
            words, source = transcribe(final, lang_code, wh["model"], wh["device"], wh["compute_type"]), "faster-whisper"
        except Exception as e:  # noqa: BLE001
            log("captions", f"whisper unavailable ({type(e).__name__}: {str(e)[:90]}); using the TTS word timings")
    if not words and fallback_words:
        words, source = fallback_words, "tts-timings"
    if not words:
        return info
    chunks = group(words)
    out_dir.mkdir(parents=True, exist_ok=True)
    info.update(source=source, words=len(words), srt=str(write_srt(chunks, out_dir / "captions.srt")),
                ass=str(write_ass(chunks, out_dir / "captions.ass", W, H, upper=lang_code in ("en", "es", "fr", "pt", "de", "it", "tr", "id"))))
    return info


def burn_mode() -> str:
    v = env("ENGINE_CAPTIONS_BURN", "overlay").lower()
    return v if v in ("overlay", "ass", "off") else "overlay"


__all__ = ["transcribe", "group", "write_srt", "write_ass", "burn_ass", "make", "burn_mode", "ass_supported", "words_from_scenes", "truthy"]
