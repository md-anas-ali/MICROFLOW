"""Hybrid visual engine: every scene is routed to the generator that suits it best.

  blender    3D, physics, space, machines            -> engine/render/blender_scene.py (headless Blender, model-written scene code)
  manim      math, formulas, graphs, step logic      -> engine/visual/motion.py   (Manim Community, Pango text, no LaTeX needed)
  remotion   charts, counters, kinetic text/subtitles-> engine/visual/motion.py   (Remotion + headless Chromium)
  cinematic  stories, places, people, history        -> engine/visual/cinematic.py (ComfyUI API -> FreeLLMAPI images -> Pollinations -> procedural)
                                                        + FFmpeg Ken Burns motion
Routing (engine/visual/director.py) is decided per scene by the FreeLLMAPI gateway and degrades to keyword rules; a generator that
fails hands the scene to the next one, ending at `cinematic`, which cannot fail (procedural art is its last step).
"""
