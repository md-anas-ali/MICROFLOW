#!/usr/bin/env python3
"""MICROFLOW render.py - plan.json -> final.mp4   (step 2 of 2, see .github/workflows/render.yml)

For every scene of plan.json:
  voice  : edge-tts (WordBoundary timing)                     -> voice.mp3, words.json
  clip   : Wan 2.2 T2V-A14B through ComfyUI, 9:16, fixed seed -> clip.mp4   (out of memory: 81 -> 49 -> 33 frames)
  scene  : clip stretched / padded to the voice length, 1080x1920, 30 fps, light colour grade, ASS captions burned in -> scene.mp4
Then all scenes are joined and the sound is normalised to -16 LUFS -> final.mp4, plus meta.json.

Resume: a scene whose scenes/scene_NN/done.json exists is not made again (the workflow keeps that folder in a cache between runs).
No GPU = a clear error and exit code 2.  No secret is read here or printed.

  python3 scripts/render.py --print-variant      GPU check + which weights to download (GITHUB_OUTPUT: variant, bundle)
  python3 scripts/render.py --work work          work/plan.json in, work/final.mp4 + work/meta.json out
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from engine.render import hardware          # noqa: E402  (GPU detection shared with the rest of the repo)
from engine.visual import comfy             # noqa: E402  (ComfyUI server + Wan 2.2 T2V graph, already tested in this repo)

FRAME_STEPS = (81, 49, 33)                  # out of memory -> fewer frames (always 4n+1 for Wan)
FPS_CLIP, FPS_OUT, W_OUT, H_OUT = 16, 30, 1080, 1920
VOICES = {"bn": "bn-BD-NanditaNeural", "en": "en-US-AriaNeural", "hi": "hi-IN-SwaraNeural", "mr": "mr-IN-AarohiNeural", "ta": "ta-IN-PallaviNeural",
          "te": "te-IN-ShrutiNeural", "ur": "ur-PK-UzmaNeural", "ar": "ar-SA-ZariyahNeural", "es": "es-ES-ElviraNeural", "fr": "fr-FR-DeniseNeural",
          "de": "de-DE-KatjaNeural", "pt": "pt-BR-FranciscaNeural", "id": "id-ID-GadisNeural", "tr": "tr-TR-EmelNeural", "ru": "ru-RU-SvetlanaNeural"}
FONTS = {"bn": "Noto Sans Bengali", "hi": "Noto Sans Devanagari", "mr": "Noto Sans Devanagari", "ta": "Noto Sans Tamil", "te": "Noto Sans Telugu",
         "ar": "Noto Sans Arabic", "ur": "Noto Sans Arabic"}


def log(msg: str) -> None:
    print(f"[render {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def die(msg: str) -> None:
    print(f"::error::{msg}", flush=True)
    sys.exit(2)


def sh(cmd: list[str], cwd: Path | None = None) -> str:
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {(r.stderr or r.stdout)[-400:].strip()}")
    return r.stdout


def seconds(path: Path) -> float:
    return float(sh(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)]))


# ------------------------------------------------------------------ GPU + model variant
def require_gpu() -> dict:
    hw = hardware.detect_ml()
    if hw["tier"] == "cpu":
        die("No usable GPU on this runner (an NVIDIA GPU with at least 6 GB VRAM is needed; nvidia-smi found none). "
            "Wan 2.2 14B cannot run on CPU. Run again when a GPU runner is online (check-gpu-runner / scripts/wake_gpu_pool.py).")
    return hw


def pick_variant(hw: dict) -> tuple[str, str]:
    """20 GB+ VRAM -> fp8 weights, less -> GGUF Q4 (smaller, ComfyUI offloads what does not fit). MF_WAN_VARIANT=fp8|gguf forces one."""
    v = os.environ.get("MF_WAN_VARIANT", "").lower()
    if v not in ("fp8", "gguf"):
        v = "fp8" if hw["tier"] in ("gpu_hi", "gpu_xl") else "gguf"
    return v, f"wan_t2v_{v}"


# ------------------------------------------------------------------ voice + captions
async def _tts(text: str, voice: str, mp3: Path) -> list[dict]:
    import edge_tts
    found, audio = [], bytearray()
    async for chunk in edge_tts.Communicate(text, voice, boundary="WordBoundary").stream():
        if chunk["type"] == "audio":
            audio += chunk["data"]
        elif chunk["type"] == "WordBoundary":          # offset / duration are in 100-nanosecond ticks
            found.append({"text": chunk["text"], "start": chunk["offset"] / 1e7, "end": (chunk["offset"] + chunk["duration"]) / 1e7})
    if not audio:
        raise RuntimeError("edge-tts returned no audio")
    mp3.write_bytes(bytes(audio))
    return found


def make_voice(text: str, voice: str, mp3: Path, words_json: Path) -> list[dict]:
    err = ""
    for attempt in range(1, 4):
        try:
            found = asyncio.run(_tts(text, voice, mp3))
            break
        except Exception as e:  # noqa: BLE001  (network hiccup: try again)
            err = str(e)[:200]
            log(f"edge-tts attempt {attempt}/3 failed: {err}")
            time.sleep(3 * attempt)
    else:
        raise RuntimeError(f"edge-tts failed 3 times: {err}")
    if not found:                                       # no timing from the service: spread the words evenly over the audio
        tokens, total = text.split(), seconds(mp3)
        found = [{"text": t, "start": total * i / len(tokens), "end": total * (i + 1) / len(tokens)} for i, t in enumerate(tokens)]
    words_json.write_text(json.dumps(found, ensure_ascii=False), encoding="utf-8")
    return found


def ass_time(t: float) -> str:
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def make_ass(found: list[dict], path: Path, font: str, per_line: int = 4) -> None:
    """4 words per line, bottom of the screen, 1080x1920."""
    head = ("[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n"
            "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, "
            "ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: Default,{font},76,&H00FFFFFF,&H000000FF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,5,2,2,60,60,260,1\n\n"
            "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    lines = []
    for k in range(0, len(found), per_line):
        group = found[k:k + per_line]
        end = found[k + per_line]["start"] if k + per_line < len(found) else group[-1]["end"] + 0.3
        text = " ".join(w["text"] for w in group).replace("{", "(").replace("}", ")")
        lines.append(f"Dialogue: 0,{ass_time(group[0]['start'])},{ass_time(max(end, group[0]['start'] + 0.2))},Default,,0,0,0,,{text}")
    path.write_text(head + "\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ video clip (Wan 2.2 through ComfyUI)
def make_clip(prompt: str, seed: int, out: Path, size: tuple[int, int], gguf: bool) -> int:
    """Returns the number of frames that finally worked."""
    last = ""
    for frames in FRAME_STEPS:
        graph = comfy.wana14b_t2v_graph(prompt, seed, size[0], size[1], frames, gguf=gguf, fps=FPS_CLIP)
        if missing := comfy.missing_nodes(graph):
            raise RuntimeError("ComfyUI is missing nodes: " + ", ".join(missing) + " (scripts/ci/setup_comfyui.sh installs ComfyUI-GGUF)")
        try:
            comfy.fetch(comfy.run_graph(graph, int(os.environ.get("COMFYUI_WAN_TIMEOUT", 2400)))[0], out)
            return frames
        except Exception as e:  # noqa: BLE001
            if not re.search(r"out of memory|OutOfMemory|allocat", str(e), re.I):
                raise
            last = str(e)[:200]
            log(f"out of memory at {frames} frames -> freeing VRAM, retrying with fewer frames")
            comfy.free()
            time.sleep(3)
    raise RuntimeError(f"out of memory even at {FRAME_STEPS[-1]} frames: {last}")


# ------------------------------------------------------------------ one scene -> scene.mp4
def compose(d: Path) -> dict:
    """clip.mp4 + voice.mp3 + captions.ass -> scene.mp4 (1080x1920, 30 fps, exactly the voice length + a short tail)."""
    clip_s, voice_s = seconds(d / "clip.mp4"), seconds(d / "voice.mp3")
    total = voice_s + 0.3
    stretch = min(total / clip_s, 1.5) if total > clip_s else 1.0         # slow the clip down a little, up to 1.5x ...
    pad = max(0.0, total - clip_s * stretch)                              # ... and freeze the last frame for the rest
    vf = (f"setpts=PTS*{stretch:.5f},fps={FPS_OUT},scale={W_OUT}:{H_OUT}:force_original_aspect_ratio=increase,crop={W_OUT}:{H_OUT},"
          "eq=contrast=1.05:saturation=1.10:gamma=0.98,"
          f"tpad=stop_mode=clone:stop_duration={pad:.3f},ass=captions.ass,format=yuv420p")
    sh(["ffmpeg", "-y", "-v", "error", "-i", "clip.mp4", "-i", "voice.mp3", "-vf", vf, "-af", "aresample=48000,apad", "-t", f"{total:.3f}",
        "-r", str(FPS_OUT), "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
        "-movflags", "+faststart", "scene.mp4"], cwd=d)
    return {"clip_seconds": round(clip_s, 2), "voice_seconds": round(voice_s, 2), "stretch": round(stretch, 3), "freeze_seconds": round(pad, 2)}


def join(scene_files: list[Path], out: Path, work: Path) -> None:
    lst = work / "concat.txt"
    lst.write_text("".join(f"file '{p.resolve()}'\n" for p in scene_files), encoding="utf-8")
    sh(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c:v", "copy", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", str(out)])


# ------------------------------------------------------------------ main
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--work", default="work")
    ap.add_argument("--print-variant", action="store_true")
    a = ap.parse_args()

    hw = require_gpu()
    variant, bundle = pick_variant(hw)
    if a.print_variant:
        log(f"GPU '{hw['gpu']}' {hw['vram_mb']} MB, tier {hw['tier']} -> Wan 2.2 T2V-A14B {variant} ({bundle})")
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a") as f:
                f.write(f"variant={variant}\nbundle={bundle}\n")
        return 0

    work = Path(a.work)
    plan_file = work / "plan.json"
    if not plan_file.is_file():
        die(f"{plan_file} not found (download the plan artifact first)")
    plan = json.loads(plan_file.read_text(encoding="utf-8"))
    scenes = plan.get("scenes") or []
    if not scenes or any(not s.get("narration", "").strip() or not s.get("video_prompt", "").strip() for s in scenes):
        die("plan.json has no scenes, or a scene without narration / video_prompt")
    for tool in ("ffmpeg", "ffprobe"):
        if subprocess.run(["which", tool], capture_output=True).returncode != 0:
            die(f"{tool} is not installed")

    lang = plan.get("language", "bn")
    voice = os.environ.get("VOICE", "").strip() or VOICES.get(lang, VOICES["en"])
    font = os.environ.get("CAPTION_FONT", "").strip() or FONTS.get(lang, "Noto Sans")
    if not sh(["fc-list", f":family={font}"]).strip():
        die(f"caption font '{font}' is not installed (apt-get install fonts-noto-core)")
    size = (576, 1024) if hw["tier"] in ("gpu_hi", "gpu_xl") else (480, 832)       # 9:16 sizes Wan 2.2 can do on that much VRAM
    base_seed = int(os.environ.get("SEED", "42"))
    log(f"'{plan.get('title', '')}' | {len(scenes)} scenes | GPU '{hw['gpu']}' {hw['vram_mb']} MB | Wan {variant} {size[0]}x{size[1]} | voice {voice} | font {font}")

    started, stats, status, error = time.time(), [], "failed", ""
    try:
        if not comfy.ensure_server(work, hw["tier"]):
            raise RuntimeError("ComfyUI did not start (see comfyui.log; scripts/ci/setup_comfyui.sh must have run)")
        done_files = []
        for i, scene in enumerate(scenes, 1):
            d = work / "scenes" / f"scene_{i:02d}"
            d.mkdir(parents=True, exist_ok=True)
            if (d / "done.json").is_file() and (d / "scene.mp4").is_file():
                log(f"scene {i}/{len(scenes)}: already finished - skipped (resume)")
                stats.append(json.loads((d / "done.json").read_text()))
                done_files.append(d / "scene.mp4")
                continue
            t0, seed = time.time(), base_seed + i * 1000                           # fixed seed per scene
            log(f"scene {i}/{len(scenes)}: {scene['narration'][:50]}")
            if not (d / "words.json").is_file():
                make_voice(scene["narration"], voice, d / "voice.mp3", d / "words.json")
            if not (d / "clip.mp4").is_file():
                frames = make_clip(scene["video_prompt"], seed, d / "clip.mp4", size, gguf=variant == "gguf")
            else:
                frames = round(seconds(d / "clip.mp4") * FPS_CLIP)
            make_ass(json.loads((d / "words.json").read_text(encoding="utf-8")), d / "captions.ass", font)
            info = {"scene": i, "seed": seed, "frames": frames, **compose(d), "seconds": round(time.time() - t0)}
            (d / "done.json").write_text(json.dumps(info))
            stats.append(info)
            done_files.append(d / "scene.mp4")
            log(f"scene {i}: done in {info['seconds']} s ({frames} frames, voice {info['voice_seconds']} s)")
        join(done_files, work / "final.mp4", work)
        status = "ok"
        log(f"final.mp4 ready: {seconds(work / 'final.mp4'):.1f} s")
    except Exception as e:  # noqa: BLE001
        error = str(e)[:500]
        print(f"::error::{error}", flush=True)
    finally:
        comfy.stop_server()
        meta = {"status": status, "error": error, "title": plan.get("title"), "topic": plan.get("topic"), "language": lang, "voice": voice,
                "gpu": hw["gpu"], "vram_mb": hw["vram_mb"], "wan_variant": variant, "resolution_generated": f"{size[0]}x{size[1]}",
                "output": f"{W_OUT}x{H_OUT} @ {FPS_OUT} fps", "scenes": stats, "total_seconds": round(time.time() - started)}
        (work / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0 if status == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
