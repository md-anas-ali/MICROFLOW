"""Deterministic picture / sound checks that need no AI."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import numpy as np


def probe_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def audio_issues(path: Path) -> list[dict]:
    s = subprocess.run(["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect", "-vn", "-f", "null", "-"],
                       capture_output=True, text=True, timeout=180).stderr
    peak = re.findall(r"max_volume: ([-\d.]+) dB", s)
    if not peak or float(peak[-1]) <= -40:
        return [{"type": "audio_silent", "severity": "major", "detail": f"max volume {peak[-1] if peak else 'n/a'} dB"}]
    return []


def segment_issues(segment: Path, audio: Path, work: Path) -> list[dict]:
    from PIL import Image
    issues, dur = audio_issues(audio), probe_duration(segment)
    for i, frac in enumerate((0.3, 0.6, 0.85)):
        f = work / f"{segment.stem}_check{i}.jpg"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{dur * frac:.2f}", "-i", str(segment), "-frames:v", "1", str(f)], timeout=60)
        if f.exists() and np.asarray(Image.open(f).convert("L").resize((270, 480)), dtype=np.float32).std() < 6:
            issues.append({"type": "blank", "severity": "major", "detail": f"frame at {frac:.0%} is almost uniform"})
    return issues
