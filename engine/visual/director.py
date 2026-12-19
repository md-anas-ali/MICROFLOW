"""Visual director: decides, scene by scene, WHICH generator draws it, and writes the small spec the non-Blender generators need.

All LLM calls go through the shared router (FreeLLMAPI gateway first). Every call has a code-only fallback, so a missing model
never stops a video.
"""
from __future__ import annotations

import importlib.util
import re
import shutil
from pathlib import Path

from .. import config
from ..core import PipelineError, env, log, truthy

GENERATORS = ("blender", "manim", "remotion", "cinematic", "ai3d")
MOTION_KINDS = ("bar_chart", "line_chart", "counter", "steps", "compare", "formula", "title", "kinetic_text")
MOVES = ("zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")

KEYWORDS = {
    "blender": r"\b(3d|orbit|planet|galaxy|black hole|space|star|moon|sun|gravity|physics|atom|molecule|cell|dna|engine|machine|rocket|satellite|"
               r"inside|structure|anatomy|wave|magnet|electric|circuit|volcano|earthquake|ocean current|solar system)\b",
    "manim": r"\b(equation|formula|theorem|proof|geometry|algebra|calculus|probability|function|graph of|sequence|prime|fibonacci|math)\b",
    "remotion": r"\b(percent|%|statistic|chart|growth|rank|compare|versus|vs\b|billion|million|trend|timeline|price|market|population|record|data|number)\b",
    "cinematic": r"\b(story|history|ancient|king|war|city|village|person|woman|man|child|mother|father|animal|forest|desert|sea|mountain|"
                 r"culture|festival|food|mystery|legend|myth|journey|emotion)\b",
}
STYLE_DEFAULT = {"zack_3d": "blender", "tech": "blender", "nature": "cinematic", "data": "remotion", "story": "cinematic"}


# ------------------------------------------------------------------ availability
def remotion_dir() -> Path:
    return Path(env("REMOTION_DIR") or Path(__file__).resolve().parent / "remotion_template")


def available() -> dict[str, bool]:
    """Which generators can really run on this machine right now."""
    manim_ok = bool(shutil.which("manim")) or importlib.util.find_spec("manim") is not None
    rd = remotion_dir()
    remotion_ok = bool(shutil.which("npx")) and (rd / "node_modules" / ".bin" / "remotion").exists()
    return {"blender": truthy("ENGINE_BLENDER_AVAILABLE", True), "manim": manim_ok and truthy("ENGINE_MANIM", True), "remotion": remotion_ok and truthy("ENGINE_REMOTION", True),
            "cinematic": truthy("ENGINE_CINEMATIC", True), "ai3d": ai3d_ready()}


# ------------------------------------------------------------------ AI 3D generator (FLUX.1 -> Wan 2.2 through ComfyUI)
_AI3D: dict = {"plan": None, "why": ""}


def set_ai3d(plan: dict | None, why: str = "") -> None:
    """The pipeline hands over the hardware plan once (engine/render/hardware.plan_models); None = the generator is off."""
    _AI3D.update(plan=plan, why=why)


def ai3d_ready() -> bool:
    plan = _AI3D["plan"]
    return bool(plan) and plan.get("wan_capable", False) and config.video_backend() in ("auto", "wan")


def ai3d_why() -> str:
    return _AI3D["why"]


def heuristic(scene: dict, style: str, avail: dict[str, bool]) -> tuple[str, str]:
    text = f"{scene.get('narration', '')} {scene.get('show', '')}".lower()
    score = {g: len(re.findall(rx, text)) for g, rx in KEYWORDS.items() if avail.get(g)}
    if scene.get("numbers") and avail.get("remotion"):
        score["remotion"] = score.get("remotion", 0) + 2
    best = max(score, key=lambda g: score[g], default="")
    if best and score[best] > 0:
        return best, "keyword rule"
    d = STYLE_DEFAULT.get(style, "blender")
    return (d if avail.get(d) else ("blender" if avail.get("blender") else "cinematic")), "style default"


# ------------------------------------------------------------------ routing
def route(router, topic: str, script: dict, style: str, lang, report: dict) -> list[dict]:
    """-> [{generator, reason}] one per scene. ENGINE_VISUALS=blender forces the old all-Blender behaviour."""
    scenes, avail = script["scenes"], available()
    forced = env("ENGINE_VISUALS").lower()
    if forced in GENERATORS:
        return [{"generator": forced if avail.get(forced) else "blender", "reason": "forced by ENGINE_VISUALS"} for _ in scenes]
    if config.video_backend() == "wan" and avail.get("ai3d"):
        return [{"generator": "ai3d", "reason": "VIDEO_BACKEND=wan"} for _ in scenes]
    if forced == "blender" or config.video_backend() == "blender" or not truthy("ENGINE_VISUAL_ROUTER", True):
        return [{"generator": "blender", "reason": "router off / VIDEO_BACKEND=blender"} for _ in scenes]
    if config.video_backend() == "cinematic":
        return [{"generator": "cinematic", "reason": "VIDEO_BACKEND=cinematic"} for _ in scenes]
    usable = [g for g in GENERATORS if avail.get(g)]
    plan: list[dict] = []
    try:
        brief = "\n".join(f'{i + 1}. narration: {s["narration"][:220]} | picture idea: {str(s.get("show", ""))[:160]}' for i, s in enumerate(scenes))
        system = "You are the visual director of a vertical short-video factory. Answer with one JSON object only."
        user = f"""Topic: "{topic}". Base look: {style}. Pick the best visual generator for EACH of the {len(scenes)} scenes. Mix generators when the story needs it; use one for all only if it truly fits.
Available generators: {", ".join(usable)}
- blender   : real 3D, physics, space, machines, anatomy, cutaways, anything that needs depth and camera moves (may be drawn by the AI 3D video model)
- manim     : maths, formulas, graphs, step-by-step logic drawn as clean animated diagrams
- remotion  : motion graphics, bar/line charts, big animated numbers, comparisons, kinetic typography
- cinematic : story pictures, places, people, history, atmosphere (AI image + slow camera move)
Scenes:
{brief}
Return JSON: {{"scenes": [{{"n": 1, "generator": "one of {"|".join(usable)}", "reason": "max 8 words"}}]}} with exactly {len(scenes)} entries."""

        def check(o):
            rows = o.get("scenes") if isinstance(o, dict) else None
            if not isinstance(rows, list) or len(rows) != len(scenes):
                raise ValueError(f"need exactly {len(scenes)} scene entries")
            out = []
            for r in rows:
                g = str((r or {}).get("generator", "")).strip().lower()
                if g not in usable:
                    raise ValueError(f"generator must be one of {'|'.join(usable)}")
                out.append({"generator": g, "reason": str(r.get("reason", ""))[:80]})
            return out
        plan, who = router.ask("visual_route", system, user, validate=check, max_attempts=6, max_tokens=900, repair_rounds=1, runner_ok=False)
        report["stages"]["visual_route"] = who
    except PipelineError as e:
        report["limits"].append("visual router: keyword rules used (" + str(e)[:80] + ")")
        plan = []
    if not plan:
        plan = [dict(zip(("generator", "reason"), heuristic(s, style, avail))) for s in scenes]
    if avail.get("ai3d"):                         # open-source 3D pipeline: every scene Blender would have drawn is made by FLUX -> Wan 2.2 instead
        plan = [{**r, "generator": "ai3d", "reason": "3D via FLUX+Wan"} if r["generator"] == "blender" else r for r in plan]
    return plan


# ------------------------------------------------------------------ specs
def _words(v, limit: int, n: int) -> list[str]:
    return [str(x).strip()[:limit] for x in (v or []) if str(x).strip()][:n]


def motion_spec(router, topic: str, scene: dict, words: list[dict], lang, generator: str, report: dict, i: int) -> dict:
    """The data a motion-graphics scene shows. Text is written in the VIDEO language, numbers only if the narration states them."""
    system = f"You design clean motion-graphics frames for vertical videos. Write every on-screen word in {lang.name}. Answer with one JSON object only."
    user = f"""Topic: "{topic}"
Scene narration ({lang.name}): {scene["narration"]}
Picture idea: {scene.get("show", "")}
Numbers mentioned: {scene.get("numbers", [])}
Choose ONE kind: bar_chart | line_chart | counter | steps | compare | formula | title | kinetic_text
Return JSON: {{"kind": "...", "title": "max 5 words", "unit": "", "items": [{{"label": "short", "value": 12.5}}], "steps": ["short step"],
 "number": 0, "text": "formula or one key phrase", "caption": "max 8 words"}}
Rules: bar_chart/line_chart/compare need 2-6 items with numeric values that the narration or well-known facts support (never invent statistics: use
kind steps or title instead); counter needs "number"; steps needs 2-5 short steps; formula uses plain unicode text (no LaTeX); kinetic_text shows the key phrase."""

    def check(o):
        if not isinstance(o, dict):
            raise ValueError("not an object")
        kind = str(o.get("kind", "")).strip().lower()
        if kind not in MOTION_KINDS:
            raise ValueError("kind must be one of " + "|".join(MOTION_KINDS))
        items = []
        for it in (o.get("items") or [])[:6]:
            try:
                items.append({"label": str(it["label"]).strip()[:24], "value": float(it["value"])})
            except (KeyError, TypeError, ValueError):
                continue
        spec = {"kind": kind, "title": str(o.get("title", "")).strip()[:48], "unit": str(o.get("unit", "")).strip()[:8], "items": items,
                "steps": _words(o.get("steps"), 40, 5), "text": str(o.get("text", "")).strip()[:80], "caption": str(o.get("caption", "")).strip()[:60]}
        try:
            spec["number"] = float(o.get("number"))
        except (TypeError, ValueError):
            spec["number"] = None
        return fix_spec(spec)
    try:
        spec, who = router.ask("motion_spec", system, user, validate=check, max_attempts=5, max_tokens=700, repair_rounds=1, runner_ok=False)
        report["stages"].setdefault("motion_spec", {})[str(i + 1)] = who
    except PipelineError as e:
        report["limits"].append(f"scene {i + 1}: motion spec from narration only ({str(e)[:70]})")
        spec = {}
    return fix_spec(spec or {}, scene, words)


def fix_spec(spec: dict, scene: dict | None = None, words: list[dict] | None = None) -> dict:
    """Make a spec renderable whatever the model returned (never raises): charts without data become steps/title, etc."""
    kind = spec.get("kind") or "kinetic_text"
    if kind in ("bar_chart", "line_chart", "compare") and len(spec.get("items") or []) < 2:
        kind = "steps" if len(spec.get("steps") or []) >= 2 else "title"
    if kind == "counter" and spec.get("number") is None:
        kind = "title"
    if kind == "steps" and len(spec.get("steps") or []) < 2:
        kind = "kinetic_text" if spec.get("text") else "title"
    out = {"kind": kind, "title": spec.get("title") or "", "unit": spec.get("unit") or "", "items": spec.get("items") or [],
           "steps": spec.get("steps") or [], "text": spec.get("text") or "", "caption": spec.get("caption") or "", "number": spec.get("number")}
    if scene is not None:
        if not out["title"]:
            out["title"] = " ".join(str(scene.get("narration", "")).split()[:5])
        if not out["text"]:
            out["text"] = " ".join(str(scene.get("narration", "")).split()[:10])
    if words is not None:
        out["words"] = [{"w": w["w"], "start": round(float(w["start"]), 3), "end": round(float(w["end"]), 3)} for w in words]
    return out


def cinematic_spec(router, topic: str, scene: dict, dur: float, lang, style: str, report: dict, i: int) -> dict:
    n_shots = 1 if dur < 4.5 else (2 if dur < 9 else 3)
    system = "You are a cinematographer writing prompts for an AI image generator. Answer with one JSON object only."
    user = f"""Topic: "{topic}". Scene narration ({lang.name}): {scene["narration"]}
Picture idea: {scene.get("show", "")}
Write {n_shots} different shot(s) for this scene. Prompts are ENGLISH, concrete (subject, setting, light, lens, mood), vertical 9:16 composition, no text, no logos, no real people's names.
Return JSON: {{"shots": [{{"prompt": "...", "move": "{"|".join(MOVES)}"}}]}}"""

    def check(o):
        shots = []
        for s in (o.get("shots") if isinstance(o, dict) else None) or []:
            p = str((s or {}).get("prompt", "")).strip()
            if len(p) >= 12:
                m = str(s.get("move", "")).strip().lower()
                shots.append({"prompt": p[:380], "move": m if m in MOVES else MOVES[len(shots) % len(MOVES)]})
        if not shots:
            raise ValueError("need at least one shot with a prompt")
        return {"shots": shots[:n_shots]}
    try:
        spec, who = router.ask("cinematic_spec", system, user, validate=check, max_attempts=5, max_tokens=700, repair_rounds=1, runner_ok=False)
        report["stages"].setdefault("cinematic_spec", {})[str(i + 1)] = who
    except PipelineError as e:
        report["limits"].append(f"scene {i + 1}: image prompt built from the script ({str(e)[:70]})")
        base = str(scene.get("show") or topic)
        spec = {"shots": [{"prompt": f"{base}, cinematic lighting, shallow depth of field, ultra detailed, vertical composition", "move": MOVES[i % len(MOVES)]}]}
    spec["style_suffix"] = {"zack_3d": "dark studio, x-ray translucent cross-section, glowing rim light, cinematic, ultra detailed", "tech": "high-tech studio lighting, sleek, detailed", "nature": "natural light, photographic, rich colour",
                            "data": "clean modern infographic backdrop, soft gradient", "story": "warm cinematic film still, soft grain"}.get(style, "cinematic")
    return spec
