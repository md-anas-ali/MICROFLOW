"""All AI prompts of the studio pipeline, in one place (English instructions, Bangla output).

Design rules baked into every prompt:
  * Output is ONLY JSON (or ONLY an SVG object) - the pipeline validates it and retries with a repair prompt.
  * Facts are never invented. Unknown numbers are left out. Each fact carries a confidence.
  * Bangla is natural Bangladeshi Bengali (bn-BD), TTS-friendly: numbers written as Bengali words, no emoji,
    no English abbreviations in the spoken text, short sentences.
  * Style and characters are decided ONCE (the style bible) and quoted in every later prompt, so all scenes match.
"""
from __future__ import annotations

import json

VISUALS = ["shark", "satellite", "anchor", "volcano", "wind_turbine", "solar_panel", "heart", "microscope",
           "server", "tower", "line_chart", "pie_chart", "character"]

SYS_JSON = ("You are a senior Bangla short-video team in one: researcher, scriptwriter, storyboard artist, "
            "art director and QC reviewer. Return ONLY valid JSON. No markdown fences, no commentary. "
            "Never invent facts, numbers, names or quotes.")


def research(topic: str, bans: list[str]) -> tuple[str, str]:
    user = f"""Research the topic for a 45-55 second YouTube Short for a Bangladeshi audience.
Topic: "{topic}"
Already used (do not repeat): {'; '.join(bans[-60:]) or 'none'}

Return JSON:
{{"angle": "one surprising, true angle in one English sentence",
  "facts": [{{"claim": "short English claim", "confidence": "high|medium|low", "why_sure": "how a reader could verify it"}}],
  "avoid": ["claims that sound true but are disputed or myths"],
  "visual_ideas": ["3-6 things that can be DRAWN simply (objects, diagrams, comparisons)"]}}
Rules: 6-9 facts. Only "high" confidence facts may become spoken lines. Prefer facts with a physical, drawable
meaning. If you are not sure of a number, say so in why_sure and set confidence to low."""
    return SYS_JSON, user


def script(topic: str, research_obj: dict, bans: list[str], scenes: int, wmin: int, wmax: int) -> tuple[str, str]:
    facts = [f for f in research_obj.get("facts", []) if str(f.get("confidence")) == "high"] or research_obj.get("facts", [])
    user = f"""Write a {scenes}-scene YouTube Shorts script in natural Bangladeshi Bengali (bn-BD).
Topic: "{topic}"
Angle: {research_obj.get('angle', '')}
Verified facts you may use (use ONLY these, nothing else as fact):
{json.dumps(facts, ensure_ascii=False)}
Do not repeat these used topics/titles: {'; '.join(bans[-60:]) or 'none'}

Story shape: scene 1 = hook (a surprising question or fact, said within 3 seconds); middle scenes each add ONE new
fact plus one small concrete detail; last scene = payoff plus a gentle question that invites comments.
Rules for the spoken text ("text"):
- Exactly {scenes} scenes. Total {wmin}-{wmax} words. Every scene 15-25 words, 1-3 short sentences.
- Write numbers as Bengali words (পঁয়তাল্লিশ হাজার), never digits. No emoji, no English abbreviations, no brackets.
- Natural spoken Bengali, not bookish. Avoid long compound words that text-to-speech mispronounces.
- Facts must come from the verified list. If unsure, leave the number out.
Return JSON:
{{"title": "Bangla title, max 70 chars, honest, curiosity without clickbait lies",
  "description": "Bangla description, 2-3 sentences",
  "tags": ["8-12 short tags, Bangla and English"],
  "thumbText": "Bangla overlay text, max 24 chars",
  "scenes": [{{"text": "Bangla narration for this scene",
               "say": "same text with hard words respelled for TTS only if needed, else same as text",
               "keywords": ["1-4 exact words copied from text to highlight"],
               "fact_ref": "which verified claim this scene uses (English, short)"}}]}}"""
    return SYS_JSON, user


def storyboard(topic: str, script_obj: dict, scenes: int) -> tuple[str, str]:
    narr = [s["text"] for s in script_obj["scenes"]]
    user = f"""You are the art director. Decide the STYLE BIBLE once, then storyboard every scene.
Topic: "{topic}"
Narration per scene: {json.dumps(narr, ensure_ascii=False)}

Return JSON:
{{"style": {{"name": "short style name",
            "palette": {{"bg_top": "#hex", "bg_bottom": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex", "light": "#hex"}},
            "mood": "one line", "line_style": "flat shapes with soft shadow | outline | gradient (pick one)",
            "theme": "dark|light"}},
  "character": {{"name": "short name", "role": "narrator/guide",
                "skin": "#hex", "shirt": "#hex", "personality": "one line",
                "appears_in": [scene numbers where the guide is shown; at least 2, at most {max(2, scenes // 2)}]}},
  "scenes": [{{"scene": 1,
              "intent": "what the viewer must understand or feel (English, one line)",
              "shot": "what is drawn: objects, positions, comparison/diagram (English, concrete)",
              "visual": "one of: {', '.join(VISUALS)} OR 'custom' when none of them fits",
              "camera": "push_in|pull_out|pan_left|pan_right|static",
              "emotion": "happy|surprised|sad|thinking",
              "character_pose": {{"show": true, "x": -260, "y": 520, "scale": 0.8}},
              "sfx_cue": "whoosh|pop|ding|rise|impact|tick|none",
              "on_screen": "optional short Bangla headline (max 4 words) or empty",
              "cards": [{{"title": "Bangla label", "value": "short value", "color": "#hex", "meter": 0.0}}]}}]}}
Rules: exactly {scenes} scenes; every colour must come from the palette (same look in every scene); the character
is the SAME person in every scene (same skin/shirt); scenes whose shot is a simple diagram may use "custom";
no real people, no logos, no copyrighted characters; keep Bangla text very short so it never overflows."""
    return SYS_JSON, user


SVG_RULES = """Canvas: viewBox "-200 -200 400 400" (centre is 0,0). Keep everything inside x,y in [-190,190].
Allowed elements only: g, path, circle, ellipse, rect, line, polyline, polygon, defs, linearGradient, radialGradient,
stop, clipPath, mask, text(NO - never use text), use(only href="#id" inside the same svg).
Allowed attributes: id, d, cx, cy, r, rx, ry, x, y, x1, y1, x2, y2, width, height, points, fill, stroke, stroke-width,
stroke-linecap, stroke-linejoin, stroke-opacity, fill-opacity, opacity, transform, offset, stop-color, stop-opacity,
gradientUnits, gradientTransform, fx, fy, clip-path, mask, class(NO).
NO script, style, image, foreignObject, filter, external href, data URIs, text. No Bangla/English letters inside the art
(captions are drawn by the engine). Use ONLY palette colours (and their transparent variants) so every scene matches."""


def scene_art(style: dict, scene: dict, narration: str, fix_hint: str = "", prev_svg: str = "") -> tuple[str, str]:
    sys_ = ("You are a vector illustrator who writes clean animated SVG for a 2D explainer. "
            "Return ONLY one JSON object. No markdown.")
    fix = (f"\nPREVIOUS ATTEMPT FAILED QC. Fix exactly this and keep the rest: {fix_hint}\nPrevious layers (JSON): {prev_svg[:3500]}\n"
           if fix_hint else "")
    user = f"""Draw the artwork for ONE scene of a vertical explainer video.
Style bible (obey exactly): {json.dumps(style, ensure_ascii=False)}
Scene intent: {scene.get('intent')}
What to draw: {scene.get('shot')}
Narration (for meaning only, do not draw its letters): {narration}
{SVG_RULES}
Make 2-5 layers (background shapes first, subject last). Give each layer a motion so the scene is alive:
anim kinds: float(amp,hz) | pulse(amp,hz) | spin(deg_per_s) | slide_in(from: left|right|up|down, dist, delay) |
fade_in(delay) | draw_on(delay) | sway(deg,hz) | none. amp is in svg units (2-14), hz 0.3-1.5, delay in seconds 0-2.
A layer that is a mouth/speaker may set "talk": true (its height follows the voice).
Return JSON: {{"layers": [{{"svg": "<g>...inner SVG markup only, no <svg> tag...</g>", "anim": {{"kind": "float", "amp": 6, "hz": 0.6}}, "talk": false}}]}}{fix}"""
    return sys_, user


def qc_frames(style: dict, scene: dict, narration: str, n_frames: int) -> tuple[str, str]:
    sys_ = "You are a strict video QC reviewer. Look at the frames. Return ONLY JSON."
    user = f"""These {n_frames} frames are from ONE scene of a vertical (9:16) Bangla explainer video, in time order.
Intended content: {scene.get('intent')} / {scene.get('shot')}
Narration: {narration}
Style bible: {json.dumps(style, ensure_ascii=False)}
Check: (1) Bangla text is complete, readable, not cut off, conjunct letters not broken into boxes or question marks;
(2) nothing important is clipped at the edges or hidden behind other objects; (3) the picture matches the intended
content; (4) colours and character match the style bible; (5) the frame is not empty/blank/garbled.
Return JSON: {{"pass": true|false, "score": 0-10,
 "issues": [{{"type": "text_clipped|text_broken|overlap|blank|wrong_content|off_style|low_contrast|other", "severity": "minor|major", "detail": "short"}}],
 "fix_hint": "one short instruction for the illustrator, empty if pass"}}
Only mark pass=false for MAJOR problems a viewer would notice."""
    return sys_, user


def repair_json(bad: str, error: str, shape: str) -> tuple[str, str]:
    return ("You repair broken JSON. Return ONLY the corrected JSON.",
            f"This text should be JSON shaped like: {shape}\nProblem: {error}\nText:\n{bad[:6000]}")


def script_fix(script_obj: dict, problems: list[str], wmin: int, wmax: int) -> tuple[str, str]:
    return SYS_JSON, (f"Fix this script. Problems: {'; '.join(problems)}. Keep the facts, the scene count and the JSON shape. "
                      f"Total words {wmin}-{wmax}. Numbers as Bengali words.\n{json.dumps(script_obj, ensure_ascii=False)}")
