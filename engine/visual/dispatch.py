"""Glue between the pipeline and the non-Blender generators: routing, spec writing, rendering, and the fallback chain.

  manim      -> remotion -> cinematic
  remotion   -> manim    -> cinematic
  cinematic  -> (procedural art inside cinematic: cannot fail)
"""
from __future__ import annotations

import shutil
from pathlib import Path

from ..core import PipelineError, log
from . import cinematic, director, motion

CHAIN = {"manim": ["manim", "remotion", "cinematic"], "remotion": ["remotion", "manim", "cinematic"], "cinematic": ["cinematic"]}


class VisualStudio:
    def __init__(self, router, report: dict, lang, work: Path, topic: str):
        self.router, self.report, self.lang, self.work, self.topic = router, report, lang, work, topic
        self.avail = director.available()
        self.report["visual_engines"] = self.avail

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
            if g != "cinematic" and not self.avail.get(g):
                errors.append(f"{g}: not installed")
                continue
            shutil.rmtree(out_dir, ignore_errors=True)
            try:
                if g == "cinematic":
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
