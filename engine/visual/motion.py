"""Motion-graphics generators: Manim (math, diagrams, charts, steps) and Remotion (charts, counters, kinetic text) -> JPEG frames.

Both render a spec (engine/visual/director.motion_spec) to an MP4 first; the MP4 is then cut into f_0000.jpg ... for the shared
overlay/compose stage (grade, subtitles, audio). Fonts: Noto via FONT_BY_LANG (installed by the workflow: fonts-noto-core).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from ..core import PipelineError, env, env_int, log
from .director import remotion_dir

FONT_BY_LANG = {"bn": "Noto Sans Bengali", "hi": "Noto Sans Devanagari", "mr": "Noto Sans Devanagari", "ta": "Noto Sans Tamil", "te": "Noto Sans Telugu",
                "ur": "Noto Naskh Arabic", "ar": "Noto Naskh Arabic", "ru": "Noto Sans"}
MANIM_SCENE = Path(__file__).resolve().parent / "manim_scene.py"


def _clean_env() -> dict:
    """Generators run model-influenced text through renderers: give them an environment without keys or tokens."""
    import re
    return {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASS|CRED|AUTH|BUNDLE", k, re.I)}


def video_to_frames(video: Path, fps: int, w: int, h: int, out_dir: Path, dur: float) -> int:
    out_dir.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", f"fps={fps},scale={w}:{h}:flags=lanczos,format=yuvj420p", "-t", f"{dur:.3f}",
                        "-q:v", "3", "-start_number", "0", str(out_dir / "f_%04d.jpg")], capture_output=True, text=True, timeout=600)
    n = len(list(out_dir.glob("f_*.jpg")))
    if r.returncode != 0 or n < 2:
        raise PipelineError("frame extraction failed: " + (r.stderr or "")[-200:])
    return n


# ------------------------------------------------------------------------ Manim
def render_manim(spec: dict, i: int, dur: float, fps: int, w: int, h: int, pal: dict, lang, work: Path, out_dir: Path) -> None:
    media = work / f"manim_{i}"
    shutil.rmtree(media, ignore_errors=True)
    media.mkdir(parents=True)
    spec_file = media / "spec.json"
    spec_file.write_text(json.dumps({**spec, "duration": dur, "w": w, "h": h, "fps": fps, "palette": pal, "font": FONT_BY_LANG.get(lang.code, "Noto Sans")},
                                    ensure_ascii=False), encoding="utf-8")
    cmd = [sys.executable, "-m", "manim", "render", str(MANIM_SCENE), "MotionScene", "--format", "mp4", "-r", f"{w},{h}", "--fps", str(fps),
           "--media_dir", str(media), "-o", "scene", "--disable_caching", "-v", "ERROR"]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=env_int("ENGINE_MANIM_TIMEOUT", 900), env={**_clean_env(), "MF_SPEC": str(spec_file)})
    vids = sorted(media.rglob("scene.mp4"))
    if r.returncode != 0 or not vids:
        raise PipelineError("manim failed: " + ((r.stderr or "") + (r.stdout or ""))[-300:])
    video_to_frames(vids[-1], fps, w, h, out_dir, dur)


# ---------------------------------------------------------------------- Remotion
def render_remotion(spec: dict, i: int, dur: float, fps: int, w: int, h: int, pal: dict, lang, work: Path, out_dir: Path) -> None:
    rd = remotion_dir()
    if not (rd / "node_modules" / ".bin" / "remotion").exists():
        raise PipelineError("Remotion is not installed (run `npm ci` in " + str(rd) + ")")
    props = {**spec, "palette": pal, "font": FONT_BY_LANG.get(lang.code, "Noto Sans"), "fps": fps, "width": w, "height": h,
             "durationInFrames": max(2, int(round(dur * fps)))}
    pf, video = work / f"remotion_{i}.json", work / f"remotion_{i}.mp4"
    pf.write_text(json.dumps(props, ensure_ascii=False), encoding="utf-8")
    cmd = ["npx", "remotion", "render", "src/index.ts", "Scene", str(video), f"--props={pf}", "--codec=h264", "--log=error",
           f"--concurrency={env_int('ENGINE_REMOTION_CONCURRENCY', 2)}", "--overwrite"]
    if env("REMOTION_BROWSER_EXECUTABLE"):                   # e.g. the Playwright Chromium the workflow installs
        cmd.append(f"--browser-executable={env('REMOTION_BROWSER_EXECUTABLE')}")
    r = subprocess.run(cmd, cwd=rd, capture_output=True, text=True, timeout=env_int("ENGINE_REMOTION_TIMEOUT", 900), env=_clean_env())
    if r.returncode != 0 or not video.exists():
        raise PipelineError("remotion failed: " + ((r.stderr or "") + (r.stdout or ""))[-300:])
    video_to_frames(video, fps, w, h, out_dir, dur)
    log("remotion", f"scene {i + 1} rendered ({spec['kind']})")


# ---------------------------------------------------------------------- AI 3D (FLUX keyframe -> Wan 2.2 clips)
def join_clips(clips: list[Path], out: Path) -> Path:
    """Concatenate Wan clips (re-encoded: they all share size/fps, but stream-copy concat of fresh mp4s is not frame-exact)."""
    if len(clips) == 1:
        return clips[0]
    lst = out.with_suffix(".txt")
    lst.write_text("".join(f"file '{c.as_posix()}'\n" for c in clips), encoding="utf-8")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", str(out)],
                       capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not out.exists():
        raise PipelineError("clip join failed: " + (r.stderr or "")[-200:])
    return out


def render_ai3d(clips: list[Path], i: int, dur: float, fps: int, w: int, h: int, work: Path, out_dir: Path) -> int:
    """Wan clips of scene i -> f_0000.jpg ... exactly `dur` seconds at the shared frame size. A clip that is a little short is held on its last frame
    (never looped: a visible loop point is worse than a 0.5 s hold); a long one is trimmed."""
    joined = join_clips(clips, work / f"ai3d_{i}.mp4")
    out_dir.mkdir(parents=True, exist_ok=True)
    smooth = os.environ.get("ENGINE_SMOOTH", "1") != "0"
    rate = f"minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:vsbmc=1" if smooth else f"fps={fps}"     # 16 fps clips -> real in-between frames
    sharp = ",unsharp=5:5:0.5:5:5:0.0" if smooth else ""
    # interpolate BEFORE the hold, so the held frame is a plain copy
    vf = (f"{rate},tpad=stop_mode=clone:stop_duration={max(0.0, dur):.3f},"
          f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h}{sharp},format=yuvj420p")
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(joined), "-vf", vf, "-t", f"{dur:.3f}", "-q:v", "3", "-start_number", "0", str(out_dir / "f_%04d.jpg")],
                       capture_output=True, text=True, timeout=600)
    n = len(list(out_dir.glob("f_*.jpg")))
    if r.returncode != 0 or n < 2:
        raise PipelineError("ai3d frame extraction failed: " + (r.stderr or "")[-200:])
    log("ai3d", f"scene {i + 1}: {len(clips)} clip(s) -> {n} frames")
    return n
