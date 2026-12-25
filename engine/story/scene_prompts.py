"""Stage 1b: per-scene generation prompts for the open-source 3D pipeline (Qwen 2.5 answers; everything has a code-only fallback).

Each scene becomes one JSON record: a FLUX.1 keyframe prompt (Pixar-style 3D render / cut-away anatomy), a Wan 2.2 motion prompt (what moves,
which camera move), and SFX cues (name from engine/audio/sfx.CUES + a short natural-language description TangoFlux can render).
Clip length is fixed by the video model (about 5 s); the pipeline chains clips when a scene's narration is longer.
"""
from __future__ import annotations

from ..audio import sfx

CAMERA = ("slow dolly in", "slow dolly out", "orbit left", "orbit right", "push-in with rack focus", "tilt up", "macro zoom into the detail")
LOOK = {
    "zack_3d": "dark studio, translucent X-ray shell with glowing edges, cut-away interior, rim light, Pixar-quality 3D render, macro detail",
    "tech": "dark studio, exploded view of glossy machined parts, glowing accents, Pixar-quality 3D render",
    "nature": "photoreal daylight, rich colour, shallow depth of field, 3D animated film look",
    "data": "clean 3D infographic stage, glossy bars and rings, soft gradient backdrop, 3D render",
    "story": "warm cinematic light, soft bokeh, stylised Pixar-like 3D characters, film still",
}
SFX_NAMES = tuple(c for c in sfx.CUES if c not in sfx.AMBIENT)


def prompt(topic: str, script: dict, style: str, durations: list[float], clip_s: float):
    scenes = script["scenes"]
    brief = "\n".join(f'{i + 1}. ({durations[i]:.1f}s) narration: {s["narration"][:200]} | picture idea: {str(s.get("show", ""))[:200]}' for i, s in enumerate(scenes))
    system = "You are the director of a vertical 3D educational short (fast, hook-first, Zack D. Films style). Answer with one JSON object only."
    user = f"""Topic: "{topic}". Look: {LOOK.get(style, LOOK['zack_3d'])}.
For EACH of the {len(scenes)} scenes write the prompts for an image model (FLUX.1) and an image-to-video model (Wan 2.2, clips of about {clip_s:.0f} s):
{brief}
Return JSON: {{"scenes": [{{"n": 1, "keyframe_prompt": "ENGLISH, concrete: subject, 3D Pixar-style render or cut-away / X-ray view, light, lens, vertical 9:16, NO text, NO logos, no real people",
 "motion_prompt": "ENGLISH, one sentence: what moves + ONE camera move (e.g. {CAMERA[0]})",
 "sfx": [{{"cue": "one of {'|'.join(SFX_NAMES)}", "at": 0.4, "description": "6-12 words, the sound to synthesise"}}]}}]}}
Rules: exactly {len(scenes)} entries in order; max 3 sfx per scene, `at` in seconds inside the scene; the keyframe must show the START of the motion; keep the same subject and colour palette across scenes. Every keyframe_prompt names the real object from the topic (e.g. "metro train driver cab"), never just "the pedal" or "the core". Do not show a human body, organs or anatomy unless the topic is about the body."""
    return system, user


def validator(n: int, durations: list[float]):
    def v(o):
        rows = o.get("scenes") if isinstance(o, dict) else None
        if not isinstance(rows, list) or len(rows) != n:
            raise ValueError(f"need exactly {n} entries in \"scenes\"")
        out = []
        for i, r in enumerate(rows):
            kp, mp = str((r or {}).get("keyframe_prompt", "")).strip(), str((r or {}).get("motion_prompt", "")).strip()
            if len(kp) < 20 or len(mp) < 8:
                raise ValueError(f"scene {i + 1}: keyframe_prompt (>= 20 chars) and motion_prompt (>= 8 chars) are required")
            cues = []
            for c in (r.get("sfx") or [])[:3]:
                name = str((c or {}).get("cue", "")).strip().lower()
                try:
                    at = float(c.get("at", 0))
                except (TypeError, ValueError):
                    at = 0.0
                if name in SFX_NAMES:
                    cues.append({"cue": name, "at": round(max(0.0, min(durations[i] - 0.3, at)), 2), "description": str(c.get("description", ""))[:120] or name})
            out.append({"keyframe_prompt": kp[:420], "motion_prompt": mp[:220], "sfx": cues})
        return out
    return v


def fallback(script: dict, style: str, durations: list[float]) -> list[dict]:
    """No model answered: build the prompts straight from the script's own `show` text."""
    out = []
    for i, s in enumerate(script["scenes"]):
        show = str(s.get("show") or s.get("narration", ""))[:220]
        out.append({"keyframe_prompt": f"{show}, {LOOK.get(style, LOOK['zack_3d'])}, vertical 9:16, no text",
                    "motion_prompt": f"subtle motion of the main subject, {CAMERA[i % len(CAMERA)]}",
                    "sfx": [{"cue": "bass_drop" if i == 0 else "air_whoosh", "at": 0.0, "description": "deep cinematic bass hit" if i == 0 else "airy whoosh"}]})
    return out
