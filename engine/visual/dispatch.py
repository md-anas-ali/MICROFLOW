"""Glue between the pipeline and the non-Blender generators: routing, spec writing, rendering, and the fallback chain.

  manim      -> remotion -> cinematic
  remotion   -> manim    -> cinematic
  cinematic  -> (procedural art inside cinematic: cannot fail)
  ai3d       -> cinematic   (FLUX.1 keyframe -> Wan 2.2 clip, pre-rendered in batches by prerender_ai3d() so each model is loaded ONCE and unloaded)
"""
from __future__ import annotations

import math
import shutil
from pathlib import Path

from .. import runtime
from ..core import PipelineError, env_int, log
from . import cinematic, director, motion

CHAIN = {"manim": ["manim", "remotion", "cinematic"], "remotion": ["remotion", "manim", "cinematic"], "cinematic": ["cinematic"], "ai3d": ["ai3d", "cinematic"]}


class VisualStudio:
    def __init__(self, router, report: dict, lang, work: Path, topic: str):
        self.router, self.report, self.lang, self.work, self.topic = router, report, lang, work, topic
        self.avail = director.available()
        self.report["visual_engines"] = self.avail
        self.ai3d: dict[int, dict] = {}                 # scene -> {"clips": [Path], "sources": [...]} (filled by prerender_ai3d)

    def plan(self, script: dict, style: str) -> list[str]:
        rows = director.route(self.router, self.topic, script, style, self.lang, self.report)
        self.report["visual_plan"] = [{"scene": i + 1, **r} for i, r in enumerate(rows)]
        gens = [r["generator"] for r in rows]
        log("visual", "routing: " + ", ".join(f"{i + 1}={g}" for i, g in enumerate(gens)))
        return gens

    def render(self, generator: str, i: int, scene: dict, words: list[dict], dur: float, style: str, pal: dict,
               out_dir: Path, fps: int, w: int, h: int) -> dict:
        """Render scene i into out_dir/f_0000.jpg... -> {"generator": actually used, "suppress_subs": bool}."""
        mspec = cspec = None
        errors = []
        for g in CHAIN.get(generator, ["cinematic"]):
            if g not in ("cinematic", "ai3d") and not self.avail.get(g):
                errors.append(f"{g}: not installed")
                continue
            shutil.rmtree(out_dir, ignore_errors=True)
            try:
                if g == "ai3d":
                    if i not in self.ai3d:
                        raise PipelineError("no pre-rendered AI 3D clip for this scene")
                    motion.render_ai3d(self.ai3d[i]["clips"], i, dur, fps, w, h, self.work, out_dir)
                    log("visual", f"scene {i + 1}: ai3d ({', '.join(self.ai3d[i]['sources'])})")
                    suppress = False
                elif g == "cinematic":
                    cspec = cspec or director.cinematic_spec(self.router, self.topic, scene, dur, self.lang, style, self.report, i)
                    info = cinematic.render(cspec, i, dur, fps, w, h, pal, self.work, out_dir, self.report)
                    log("visual", f"scene {i + 1}: cinematic ({', '.join(info['sources'])})")
                    suppress = False
                else:
                    mspec = mspec or director.motion_spec(self.router, self.topic, scene, words, self.lang, g, self.report, i)
                    spec = mspec
                    if g == "manim" and spec["kind"] == "kinetic_text":
                        spec = {**spec, "kind": "title"}                  # Manim has no word-timed text: plain title instead
                    (motion.render_manim if g == "manim" else motion.render_remotion)(spec, i, dur, fps, w, h, pal, self.lang, self.work, out_dir)
                    suppress = g == "remotion" and spec["kind"] == "kinetic_text"   # its own word-timed subtitles replace the burned-in ones
                    log("visual", f"scene {i + 1}: {g} ({spec['kind']})")
                if g != generator:
                    self.report["limits"].append(f"scene {i + 1}: {generator} failed, {g} used ({'; '.join(errors)[:140]})")
                return {"generator": g, "suppress_subs": suppress}
            except Exception as e:  # noqa: BLE001 - any generator failure hands the scene to the next one
                errors.append(f"{g}: {type(e).__name__}: {str(e)[:100]}")
                log("visual", f"scene {i + 1}: {g} failed ({errors[-1]}); next generator")
        raise PipelineError(f"scene {i + 1}: no visual generator worked ({'; '.join(errors)[:300]})")


    # ------------------------------------------------------------------ Stage 2 + 3 in batches
    def prerender_ai3d(self, idx: list[int], prompts: list[dict], durs: list[float], plan: dict, dry_run: bool = False) -> list[int]:
        """FLUX.1 keyframes for all scenes, then Wan 2.2 clips for all scenes. Each model stays loaded for its whole batch and is unloaded after it
        (runtime.stage), so VRAM never holds both. Returns the scenes that FAILED (the pipeline gives them to Blender / cinematic)."""
        from . import comfy, flux
        failed: list[int] = []
        geo = comfy.video_geometry(plan, dry_run)
        clip_s = geo["frames"] / geo["fps"]
        direct_t2v = plan.get("wan") == "1.3b_gguf" or plan.get("flux") == "none"
        missing = comfy.have_models(plan)
        if missing and not direct_t2v:
            raise PipelineError("model files missing: " + ", ".join(missing[:4]) + " (python3 scripts/ci/models.py fetch)")
        runtime.ensure_disk(runtime.models_root(), 2, "AI 3D render")
        keys: dict[int, Path] = {}
        sources: dict[int, list[str]] = {}
        comfy_up = comfy.ensure_server(self.work / "comfy", plan["tier"])
        try:
            if not direct_t2v:
                with runtime.stage("stage2-flux-keyframes", self.report):
                    for i in idx:
                        key = self.work / f"key_{i}.png"
                        try:
                            src = flux.keyframe(prompts[i]["keyframe_prompt"], 7000 + i, key, geo["w"], geo["h"], plan)
                            keys[i], sources[i] = key, [src]
                            log("flux", f"scene {i + 1}: keyframe via {src}")
                        except PipelineError as e:
                            log("flux", f"scene {i + 1}: {str(e)[:140]}")
                            failed.append(i)
                comfy.free()
            if not comfy_up:
                raise PipelineError("Wan 2.1 T2V needs a ComfyUI server (none reachable / startable)")
            with runtime.stage("stage3-wan-clips", self.report):
                targets = list(idx) if direct_t2v else list(keys)
                for i in targets:
                    n = max(1, min(env_int("AI3D_MAX_CLIPS", 1), math.ceil((durs[i] - 0.25) / clip_s)))
                    clips = []
                    try:
                        for k in range(n):
                            motion_prompt = prompts[i]["motion_prompt"] + ("" if k == 0 else ", continuing the same shot")
                            if direct_t2v:
                                clip = comfy.wan_t2v_clip(comfy.t2v_prompt(prompts[i]["keyframe_prompt"], motion_prompt), 9000 + 10 * i + k, self.work / f"clip_{i}_{k}.mp4", plan, dry_run)
                            else:
                                prev = keys[i] if k == 0 else comfy.last_frame(clips[-1], self.work / f"last_{i}_{k - 1}.png")
                                clip = comfy.wan_clip(prev, motion_prompt, 9000 + 10 * i + k, self.work / f"clip_{i}_{k}.mp4", plan, dry_run)
                            clips.append(clip["path"])
                        base_src = ["t2v-1.3b-gguf"] if direct_t2v else sources[i]
                        self.ai3d[i] = {"clips": clips, "sources": base_src + [f"wan-{plan['wan']}x{n}"]}
                        log("wan", f"scene {i + 1}: {n} clip(s) of {clip_s:.1f}s rendered")
                    except PipelineError as e:
                        log("wan", f"scene {i + 1}: {str(e)[:160]}")
                        failed.append(i)
                        comfy.free()
        finally:
            comfy.stop_server() if comfy_up else None
            runtime.release_memory("ai3d batch")
        self.report["ai3d"] = {"geometry": geo, "variant": plan["wan"], "rendered": sorted(self.ai3d), "failed": sorted(set(failed))}
        return sorted(set(failed))
