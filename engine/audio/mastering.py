"""Final assembly with ffmpeg: join scenes, duck the music under the voice, loudness-normalise to -14 LUFS."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from ..core import PipelineError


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


def synth_bgm(dur: float, out: Path) -> None:
    d = f"{dur:.2f}"
    run(["ffmpeg", "-y",
         "-f", "lavfi", "-i", f"sine=frequency=110:duration={d}",
         "-f", "lavfi", "-i", f"sine=frequency=165:duration={d}",
         "-f", "lavfi", "-i", f"anoisesrc=color=pink:duration={d}:amplitude=0.02",
         "-filter_complex", "[0:a][1:a][2:a]amix=inputs=3:normalize=0,lowpass=f=900,volume=0.6[a]",
         "-map", "[a]", "-ac", "2", "-ar", "48000", "-c:a", "pcm_s16le", str(out)])


def mix_and_normalize(joined: Path, bgm: Path, dur: float, out_m4a: Path) -> None:
    """Sidechain-duck the music under the voice, then two-pass loudnorm to -14 LUFS."""
    pre = out_m4a.with_name("mix_pre.wav")
    run(["ffmpeg", "-y", "-i", str(joined), "-stream_loop", "-1", "-i", str(bgm), "-filter_complex",
         "[0:a]aresample=48000,asplit=2[v][vk];"
         f"[1:a]aresample=48000,volume=0.32,atrim=0:{dur:.3f}[bgm];"
         "[bgm][vk]sidechaincompress=threshold=0.02:ratio=8:attack=15:release=350[duck];"
         "[v][duck]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95[m]",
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
