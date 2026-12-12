"""Quality control: pixel + audio checks (always), vision-model review of frames (when a free vision model exists),
optional speech-to-text comparison (faster-whisper, when installed). Returns issues; the studio regenerates only
the failing scenes."""
from __future__ import annotations

import difflib
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from . import prompts
from .common import log


def probe_duration(p: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def extract_frames(video: Path, dur: float, n: int, out_dir: Path) -> list[Path]:
    out = []
    for i in range(n):
        t = dur * (0.32 + 0.56 * i / max(1, n - 1))
        f = out_dir / f"{video.stem}_f{i}.jpg"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1", "-q:v", "3", str(f)], timeout=60)
        if f.exists():
            out.append(f)
    return out


def pixel_issues(frames: list[Path]) -> list[dict]:
    from PIL import Image
    issues = []
    for f in frames:
        a = np.asarray(Image.open(f).convert("L").resize((270, 480)), dtype=np.float32)
        body = a[75:340]                       # the stage card area
        if body.std() < 6:
            issues.append({"type": "blank", "severity": "major", "detail": f"{f.name}: stage area almost uniform"})
        cap = a[360:430]                       # caption band
        if cap.std() < 8:
            issues.append({"type": "text_broken", "severity": "major", "detail": f"{f.name}: caption band empty"})
    return issues


def audio_issues(audio_or_video: Path, expect_dur: float | None = None) -> list[dict]:
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(audio_or_video), "-af", "volumedetect,silencedetect=n=-45dB:d=1.2",
                        "-vn", "-f", "null", "-"], capture_output=True, text=True, timeout=180)
    s, issues = r.stderr, []
    mx = re.findall(r"max_volume: ([-\d.]+) dB", s)
    mean = re.findall(r"mean_volume: ([-\d.]+) dB", s)
    if not mx or float(mx[-1]) <= -40:
        issues.append({"type": "audio_silent", "severity": "major", "detail": f"max volume {mx[-1] if mx else 'n/a'} dB"})
    elif mean and float(mean[-1]) < -38:
        issues.append({"type": "audio_quiet", "severity": "minor", "detail": f"mean {mean[-1]} dB"})
    if float(mx[-1] if mx else -99) > -0.1:
        issues.append({"type": "audio_clipping", "severity": "minor", "detail": "peak at 0 dB"})
    sil = re.findall(r"silence_duration: ([\d.]+)", s)
    if sil and max(float(x) for x in sil) > 2.0 and expect_dur and expect_dur < 12:
        issues.append({"type": "audio_gap", "severity": "minor", "detail": f"silence of {max(float(x) for x in sil):.1f}s"})
    return issues


def asr_issues(voice: Path, text: str) -> list[dict]:
    """Optional: transcribe the narration and compare with the script (needs faster-whisper + a model)."""
    try:
        from faster_whisper import WhisperModel
    except Exception:  # noqa: BLE001
        return []
    try:
        m = WhisperModel("small", device="cpu", compute_type="int8")
        segs, _ = m.transcribe(str(voice), language="bn", beam_size=1)
        heard = "".join(s.text for s in segs)
    except Exception as e:  # noqa: BLE001
        log("qc", f"asr skipped ({type(e).__name__})")
        return []
    norm = lambda x: re.sub(r"[\s\W_]+", "", x)
    ratio = difflib.SequenceMatcher(None, norm(heard), norm(text)).ratio()
    log("qc", f"asr similarity {ratio:.2f}")
    return [{"type": "mispronunciation", "severity": "major", "detail": f"speech/text similarity {ratio:.2f}"}] if ratio < 0.45 else []


def vision_review(finder, style, scene, narration, frames: list[Path]):
    if not frames:
        return None
    sysm, user = prompts.qc_frames(style, scene, narration, len(frames))
    def check(o):
        if not isinstance(o, dict) or "pass" not in o:
            raise ValueError("missing pass")
        o["issues"] = [i for i in (o.get("issues") or []) if isinstance(i, dict)]
        return o
    try:
        obj, who = finder.ask("qc_vision", sysm, user, images=[f.read_bytes() for f in frames], validate=check,
                              max_attempts=4, max_tokens=900, timeout=90)
        obj["reviewer"] = who
        return obj
    except Exception as e:  # noqa: BLE001 - no vision model available is not a failure of the video
        log("qc", f"vision review unavailable ({str(e)[:100]})")
        return None


def review_scene(finder, style, scene, narration, anim: Path, voice: Path, idx: int, work: Path) -> dict:
    dur = probe_duration(anim)
    frames = extract_frames(anim, dur, 3, work)
    issues = pixel_issues(frames) + audio_issues(voice, dur) + asr_issues(voice, narration)
    v = vision_review(finder, style, scene, narration, frames)
    if v:
        issues += [i for i in v["issues"] if i.get("severity") == "major" or not v.get("pass", True)]
    major = [i for i in issues if i.get("severity") == "major"]
    hint = (v or {}).get("fix_hint") or "; ".join(i.get("detail", "") for i in major)[:300]
    return {"scene": idx + 1, "pass": not major, "issues": issues, "fix_hint": hint,
            "vision": bool(v), "vision_score": (v or {}).get("score"), "reviewer": (v or {}).get("reviewer")}
