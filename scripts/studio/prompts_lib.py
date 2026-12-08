"""Prompts of the 3-model pipeline. English instructions, Bangla output. Every answer is ONE JSON object."""
from __future__ import annotations

import json

from .modes import MODES
from .scene_program import ANIMS, BG_KINDS, CAMS
from . import sfx

SYS = ("You are one member of a Bangla short-video team. Return ONLY one valid JSON object. No markdown fences, no commentary. "
       "Never invent facts, numbers, names or quotes.")
TAGS = ["man", "woman", "boy", "girl", "old", "adult", "young", "village", "teacher", "farmer", "mother", "student", "hijab", "beard", "glasses"]
EMOTIONS = ["neutral", "happy", "laughing", "surprised", "sad", "scared", "angry", "thinking"]
SFX_NOW = [c for c in sfx.CUES if c not in sfx.AMBIENT]


# ------------------------------------------------------------- stage 1: Gemma ----
def research(topic: str) -> tuple[str, str]:
    return SYS, f"""Collect the facts for a short vertical video for a Bangladeshi audience.
Topic: "{topic}"
Return JSON: {{"angle": "one true, surprising angle (English, one sentence)",
 "facts": [{{"claim": "short English claim", "confidence": "high|medium|low", "why_sure": "how a reader can verify it"}}],
 "avoid": ["common myths about this topic"]}}
Rules: 5-8 facts. Mark confidence high ONLY when you are certain. If unsure of a number, leave it out. Never make up sources."""


def script(topic: str, mode: str, rs: dict, scenes: int, wmin: int, wmax: int, bans: list[str]) -> tuple[str, str]:
    facts = [f for f in rs.get("facts", []) if str(f.get("confidence")) == "high"] or rs.get("facts", [])
    shape = ("a gentle village-style STORY with 2-3 characters who talk to each other; the narrator links the scenes"
             if mode == "storybook" else
             "a lively explainer: a narrator plus 1-2 characters who ask and answer short questions; concrete numbers and comparisons")
    user = f"""Write the script of a {scenes}-scene vertical video in natural Bangladeshi Bengali (bn-BD): {shape}.
Topic: "{topic}"
Angle: {rs.get('angle', '')}
Verified facts (use ONLY these as facts): {json.dumps(facts, ensure_ascii=False)}
Do not repeat these used titles: {'; '.join(bans[-40:]) or 'none'}

Rules for every spoken text:
- Emotional, warm, spoken Bengali (not bookish). Short sentences. Characters sound like real people, each with his/her own way of speaking.
- Write numbers as Bengali words, never digits. No emoji, no English letters, no brackets.
- Scene 1 hooks within 3 seconds; the middle scenes add ONE new fact each; the last scene pays off and invites a comment.
- Exactly {scenes} scenes. Total {wmin}-{wmax} words across ALL spoken text. Each scene: one narrator line and 0-3 dialogue lines.
- 'cast' = 1 to 3 characters (not the narrator). id is c1, c2, c3. tags come ONLY from: {', '.join(TAGS)}.
Return JSON: {{"title": "Bangla title, max 70 chars, honest", "description": "Bangla, 2-3 sentences", "tags": ["8-12 short tags"],
 "thumbText": "Bangla, max 24 chars",
 "cast": [{{"id": "c1", "name": "Bangla name", "role": "one English line", "tags": ["old", "man"]}}],
 "scenes": [{{"narration": "Bangla narrator line", "dialogue": [{{"speaker": "c1", "text": "Bangla line", "emotion": "{'|'.join(EMOTIONS)}"}}],
              "keywords": ["1-3 words copied exactly from the spoken text"]}}]}}"""
    return SYS, user


# ------------------------------------------------------------ stage 2: Qwen3-14B ----
def storyboard(topic: str, mode: str, script_obj: dict, cast_info: list[dict], scenes: int) -> tuple[str, str]:
    brief = []
    for i, s in enumerate(script_obj["scenes"]):
        brief.append({"scene": i + 1, "narration": s.get("narration", ""), "dialogue": [{"speaker": d["speaker"], "text": d["text"], "emotion": d.get("emotion", "neutral")} for d in s.get("dialogue", [])]})
    m = MODES[mode]
    user = f"""You are the director. Plan the whole video: scene split, staging, camera zoom, sound effects.
Look of this video: {m['look']}.
Topic: "{topic}"
Cast (each has a ready-made drawing): {json.dumps(cast_info, ensure_ascii=False)}
Script by scene (Bangla; read it for meaning): {json.dumps(brief, ensure_ascii=False)}

Return JSON:
{{"style": {{"palette": {{"bg_top": "#hex", "bg_bottom": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex", "light": "#hex"}}, "mood": "one line"}},
 "scenes": [{{"scene": 1,
   "intent": "what the viewer must feel/understand (English)",
   "setting": "one of: {', '.join(BG_KINDS)}",
   "camera": {{"move": "one of: {', '.join(CAMS)}", "zoom": 1.05-1.3}},
   "actors": [{{"id": "c1", "x": 0.0-1.0, "y": 0.45-0.8, "h": 0.3-0.55, "emotion": "{'|'.join(EMOTIONS)}", "flip": false}}],
   "props": ["2-4 simple English nouns to show next to the actors (object, place, animal, plant, vehicle)"],
   "graphic": "none | map | chart | cards | icons",
   "on_screen": "optional Bangla headline, max 4 words, else empty",
   "sfx_plan": [{{"cue": "one of: {', '.join(SFX_NOW)}", "at": 0.0-1.0, "gain": 0.2-0.8}}],
   "ambient": "one of: none, {', '.join(sfx.AMBIENT)}"}}]}}
Rules: exactly {scenes} scenes in order. Actors of one scene stand at least 0.25 apart in x. A character looks the same in every scene.
1-3 sfx per scene, only where the story really has that sound. Palette colours are 6-digit hex and fit the look. No real people, logos or copyrighted characters."""
    return SYS, user


# ------------------------------------------------------------- stage 3: Qwen3-8B ----
def scene_program(mode: str, listing: str, palette: dict, sb_scene: dict, narration: str, cast_refs: list[dict], dur_hint: float, fix_hint: str = "", prev: str = "") -> tuple[str, str]:
    mlook = MODES[mode]["look"]
    ex = ('{"background": {"kind": "rural_day"}, "camera": {"move": "push_in", "zoom": 1.15}, "layers": ['
          '{"type": "peep", "character": "grandpa", "emotion": "happy", "x": 0.3, "y": 0.62, "h": 0.42, "anim": "float", "actor": "c1"},'
          '{"type": "asset", "lib": "open_doodles", "id": "plant", "x": 0.75, "y": 0.66, "h": 0.3, "anim": "sway", "ink": "#3a2a1a", "accent": "#3f7d4e"},'
          '{"type": "icon", "name": "sun", "x": 0.82, "y": 0.14, "h": 0.1, "anim": "draw", "color": "#d2691e"}]}'
          if mode == "storybook" else
          '{"background": {"kind": "plain"}, "camera": {"move": "push_in", "zoom": 1.1}, "layers": ['
          '{"type": "asset", "lib": "humaaans", "id": "standing3", "variant": "a", "x": 0.3, "y": 0.62, "h": 0.5, "anim": "slide_left", "actor": "c1"},'
          '{"type": "chart", "kind": "bar", "labels": ["A", "B", "C"], "values": [3, 6, 9], "x": 0.7, "y": 0.5, "h": 0.28, "anim": "pop"},'
          '{"type": "card", "title": "Bangla label", "value": "42", "x": 0.7, "y": 0.78, "h": 0.1, "anim": "pop"}]}')
    fix = f"\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix exactly this: {fix_hint}\nPrevious answer: {prev[:2500]}\n" if fix_hint else ""
    user = f"""Compose ONE scene of a vertical (9:16) video from READY-MADE parts. Do not draw people, animals or icons yourself: pick ids from the list.
Look: {mlook}.   Scene length about {dur_hint:.0f} s.   Palette: {json.dumps(palette)}
Storyboard of this scene: {json.dumps({k: sb_scene.get(k) for k in ('intent', 'setting', 'camera', 'actors', 'props', 'graphic')}, ensure_ascii=False)}
Narration of the scene (Bangla, for meaning only; never put it in an svg): {narration[:400]}
Cast drawings to use for the actors: {json.dumps(cast_refs, ensure_ascii=False)}

PARTS YOU MAY USE (use only these ids):
{listing}
Other layer types: card {{title (short Bangla), value, meter 0-1}}, chart {{kind bar|line, labels (<=6), values}}, map {{from [lon,lat], to [lon,lat], vehicle plane|bus|train|car|ship|dot}}, title {{text (Bangla, max 4 words)}}, svg {{markup: a SMALL <g>..</g> of simple shapes (path, circle, rect, ellipse, polygon, line, linearGradient only), only when no ready-made part fits}}.
Every layer: x, y (centre, 0-1 of the screen), h (height, 0.05-0.9 of the screen height), anim (one of {', '.join(ANIMS)}), optional from/to seconds, flip, actor (an actor id for people).
Rules: every storyboard actor must appear once as a peep/asset layer with its actor id; 4-9 layers in total; keep the lower 22% of the screen free (subtitles); nothing important outside 0.08-0.92. Background kind is one of: {', '.join(BG_KINDS)}.
Return JSON like this example (shape only): {ex}{fix}"""
    return "You compose animated scenes from ready-made vector parts. Return ONLY one JSON object.", user
