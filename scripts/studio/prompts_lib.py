"""Prompts of the zero-asset pipeline (written for the free cloud models: Gemini / Llama-70B / Qwen3-32B class). English instructions, Bangla output. Every answer is ONE JSON object.

  research     verified facts (no invention)
  script       a story people WANT to hear: 3-second hook, drama, emotion, living dialogue, payoff
  storyboard   the director: scene split, staging, camera, SFX, art direction
  rig_body     a character drawn from scratch (SVG): body, head, arm
  rig_faces    the same character's 8 expressions, talking mouth, blink
  scene_code   one scene written from scratch: layered background, props, acting, info cards, camera path, effects

No stock image, no icon set, no ready-made character: the model writes all of it.
"""
from __future__ import annotations

import json

from . import sfx
from .modes import MODES
from .procedural import EMOTIONS as _EMO
from .scene_code import ANIMS, BG_KINDS, CAMS, ENTERS, LIGHTS, PARTICLES

SYS = ("You are one member of a Bangla short-video team. Return ONLY one valid JSON object. No markdown fences, no commentary. "
       "Never invent facts, numbers, names or quotes.")
CODE_SYS = ("You are an animator who writes SVG code from scratch (no stock art, no copying known artwork). "
            "Return ONLY one valid JSON object. No markdown fences, no commentary. Inside JSON strings write every SVG attribute with SINGLE quotes (').")
TAGS = ["man", "woman", "boy", "girl", "old", "adult", "young", "village", "teacher", "farmer", "mother", "student", "hijab", "beard", "glasses"]
EMOTIONS = list(_EMO)
SFX_NOW = [c for c in sfx.CUES if c not in sfx.AMBIENT]
ALLOWED_TAGS = "g, path, circle, ellipse, rect, line, polyline, polygon, defs, linearGradient, radialGradient, stop, clipPath, mask, use, filter (feGaussianBlur / feDropShadow only), pattern"

# A classic boring opening: the script validator rejects scripts that start like this.
BORING_OPENERS = ("আসসালামু", "আস্সালামু", "স্বাগতম", "আজকের ভিডিও", "আজকের এই ভিডিও", "হ্যালো বন্ধুরা", "নমস্কার", "ভিডিওতে আমরা")


# ------------------------------------------------------------- stage 1: facts ----
def research(topic: str) -> tuple[str, str]:
    return SYS, f"""Collect the facts for a short vertical video for a Bangladeshi audience.
Topic: "{topic}"
Return JSON: {{"angle": "one true, SURPRISING angle that makes a person say 'wait, what?' (English, one sentence)",
 "facts": [{{"claim": "short English claim", "confidence": "high|medium|low", "why_sure": "how a reader can verify it"}}],
 "avoid": ["common myths about this topic"]}}
Rules: 5-8 facts. Prefer facts that are surprising, human, or contradict what people assume. Mark confidence high ONLY when you are certain. If unsure of a number, leave it out. Never make up sources."""


# ------------------------------------------------------------- stage 2: script ----
CRAFT = """HOW TO WRITE A SCRIPT PEOPLE CANNOT STOP LISTENING TO (follow all of it):
1. THE HOOK (first 3 seconds = the first spoken line, at most 9 words). Use ONE of: (a) a shocking contradiction, (b) a question that hurts to leave unanswered, (c) the middle of a dramatic moment - start inside the action or an argument, (d) a bold promise with a price ("এই একটা ভুলে কৃষক সব হারায়"). NEVER start with a greeting, a channel intro, "আজকের ভিডিওতে", or the topic name.
2. OPEN LOOP. The hook raises a question; do NOT answer it until the last two scenes. Every scene ends with a small reason to stay: a half-revealed fact, a surprise at the door, a "কিন্তু..." turn.
3. EMOTION CURVE. curiosity -> tension -> surprise -> a human, warm or painful moment -> relief and payoff. At least one scene must make the listener feel something (a laugh, a lump in the throat, a gasp). Show what the characters FEEL through what they do and say, not through adjectives.
4. LIVING DIALOGUE. Characters interrupt each other, tease, gasp, argue, whisper, laugh. Short lines (2-9 words) that sound like real Bangladeshi speech ("আরে!", "বলো কী!", "ধুর, তা না!", "দাঁড়াও দাঁড়াও"). Each character talks differently (a grandfather uses proverbs and a slow rhythm; a child asks 'কেন?' and rushes). In at least half the scenes the characters talk to each other; the narrator only links, never repeats what they just said.
5. SHOW, DON'T LECTURE. Use concrete things the eye and ear can catch (the smell of wet soil, a cracked phone screen, a pot boiling over) instead of abstract words. One new fact per middle scene, delivered as a discovery, never as a lesson.
6. RHYTHM. Mix very short lines with one longer line; end key lines on the strongest word. No filler, no repeated information, no moral lecture.
7. THE LAST SCENE pays off the hook with a twist or a hard truth, then ends with ONE question that makes people comment, ideally echoing the very first line (so the video loops).
8. MYSTERY. In scene 1 or 2 plant ONE unexplained detail that the listener must solve (a strange sound at night, a locked box, a sentence a character refuses to finish, something that should not be there). Hint at it again in the middle (\"কিন্তু ওটা কী ছিল...?\") and explain it only in the payoff. Never explain it early.
9. FEELING WORDS AND SOUND WORDS. Bangla is rich in feeling: use physical, spoken-Bangla expressions that the ear believes (বুক ধড়ফড় করছে, গা ছমছম করছে, গলা শুকিয়ে গেল, চুপ, ফিসফিস, ধপ করে, হঠাৎ). Use them where the character really feels it, one or two per scene, never as decoration.
10. THE FACES MUST CHANGE. Every dialogue line gets the emotion the character truly has in that moment, and across the story the characters go through at least 3 different emotions (for example thinking -> surprised -> scared -> sad -> laughing). A character never stays neutral for a whole scene.
11. HONESTY. The drama comes from how it is told. Facts stay exactly as in the verified list."""


def script(topic: str, mode: str, rs: dict, scenes: int, wmin: int, wmax: int, bans: list[str]) -> tuple[str, str]:
    facts = [f for f in rs.get("facts", []) if str(f.get("confidence")) == "high"] or rs.get("facts", [])
    shape = ("a gripping village-style STORY with 2-3 characters who talk to each other; the narrator links the scenes"
             if mode == "storybook" else
             "a fast, lively explainer-drama: a narrator plus 1-2 characters who argue, ask and answer short questions; concrete numbers and comparisons")
    user = f"""Write the script of a {scenes}-scene vertical video in natural Bangladeshi Bengali (bn-BD): {shape}.
Topic: "{topic}"
Angle: {rs.get('angle', '')}
Verified facts (use ONLY these as facts): {json.dumps(facts, ensure_ascii=False)}
Myths to avoid: {json.dumps(rs.get('avoid', [])[:4], ensure_ascii=False)}
Do not repeat these used titles: {'; '.join(bans[-40:]) or 'none'}

{CRAFT}

Hard rules for every spoken text:
- Write numbers as Bengali words, never digits. No emoji, no English letters, no brackets. Punctuation: use ? ! । and ... (the voice acts on them).
- Exactly {scenes} scenes. Total {wmin}-{wmax} words across ALL spoken text. Each scene: one narrator line (may be empty when the dialogue carries it) and 0-3 dialogue lines.
- 'cast' = 1 to 3 characters (not the narrator). id is c1, c2, c3. tags come ONLY from: {', '.join(TAGS)}. 'look' = one English line an artist can draw from (age, clothes, hair, one signature item).
Return JSON: {{"hook": "the exact first spoken line (max 9 words)", "title": "Bangla title that creates curiosity, max 70 chars, honest", "description": "Bangla, 2-3 sentences", "tags": ["8-12 short tags"],
 "thumbText": "Bangla, max 24 chars, a teaser",
 "cast": [{{"id": "c1", "name": "Bangla name", "role": "one English line", "look": "English visual description", "tags": ["old", "man"]}}],
 "scenes": [{{"beat": "hook|curiosity|tension|surprise|heart|payoff", "narration": "Bangla narrator line", "dialogue": [{{"speaker": "c1", "text": "Bangla line", "emotion": "{'|'.join(EMOTIONS)}"}}],
              "keywords": ["1-3 words copied exactly from the spoken text"]}}]}}"""
    return SYS, user


# ------------------------------------------------------------- stage 3: director ----
def storyboard(topic: str, mode: str, script_obj: dict, cast_info: list[dict], scenes: int) -> tuple[str, str]:
    brief = []
    for i, s in enumerate(script_obj["scenes"]):
        brief.append({"scene": i + 1, "beat": s.get("beat", ""), "narration": s.get("narration", ""),
                      "dialogue": [{"speaker": d["speaker"], "text": d["text"], "emotion": d.get("emotion", "neutral")} for d in s.get("dialogue", [])]})
    m = MODES[mode]
    user = f"""You are the director. Plan the whole video: scene split, staging, camera, sound effects and art direction.
Look of this video: {m['look']}.
Topic: "{topic}"
Cast (every character will be DRAWN from scratch by an artist, so keep them consistent): {json.dumps(cast_info, ensure_ascii=False)}
Script by scene (Bangla; read it for meaning and emotion): {json.dumps(brief, ensure_ascii=False)}

Return JSON:
{{"style": {{"palette": {{"bg_top": "#hex", "bg_bottom": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex", "light": "#hex"}}, "mood": "one line: colour + light + feeling of the whole video"}},
 "scenes": [{{"scene": 1,
   "intent": "what the viewer must feel/understand (English)",
   "place": "one English sentence describing exactly what the artist must paint: place, time of day, weather, 3 concrete details",
   "setting": "closest of: {', '.join(BG_KINDS)} (only used if the painting fails)",
   "camera": {{"move": "one of: {', '.join(CAMS)}", "zoom": 1.05-1.3}},
   "actors": [{{"id": "c1", "x": 0.0-1.0, "y": 0.45-0.8, "h": 0.3-0.55, "emotion": "{'|'.join(EMOTIONS)}", "flip": false}}],
   "props": ["2-4 simple English nouns the artist must DRAW in the scene (object, animal, plant, vehicle, building)"],
   "graphic": "none | cards | chart",
   "on_screen": "optional Bangla headline, max 4 words, else empty",
   "sfx_plan": [{{"cue": "one of: {', '.join(SFX_NOW)}", "at": 0.0-1.0, "gain": 0.2-0.8}}],
   "ambient": "one of: none, {', '.join(sfx.AMBIENT)}"}}]}}
Rules: exactly {scenes} scenes in order. Actors of one scene stand at least 0.25 apart in x. A character looks the same in every scene.
Make the scenes visually DIFFERENT from each other (time of day, place, camera) and let light and colour follow the emotion curve of the script (warm for heart, cold or dark for tension, bright for the payoff).
SOUND: every scene gets 2-3 sfx cues - one when the scene opens (whoosh / pop / footsteps / impact) and one exactly on its emotional peak (heartbeat or rise for tension, ding or coin for a discovery, thunder or impact for a shock, pop for a laugh) - plus an 'ambient' loop that fits the place (birds, wind, rain, water, crowd, fire). Only use a sound the story really has.
Palette colours are 6-digit hex and fit the look. No real people, logos or copyrighted characters."""
    return SYS, user


# ------------------------------------------------------------- stage 4: characters ----
RIG_CONTRACT = """CANVAS: viewBox 0 0 200 420, the character stands facing the viewer, centred at x=100, feet touching y=410.
- legs/skirt: y 270..408 (shoes at the bottom). torso: y 175..285, shoulders x 52..148. neck: x 90..110, y 150..180.
- HEAD: an ellipse centred (100,112), rx about 46, ry about 54 (spans y 58..166). Ears at x 55 and 145. Hair and hat sit on/around it.
- The FACE (eyes at (80,112) and (120,112), brows at y 94, mouth at (100,142)) is NOT part of the head drawing: faces are drawn separately, so leave the face area as clean skin.
- body = legs, shoes, torso, clothes, neck and the LEFT arm (viewer's left, x<52) hanging down. NO head, NO right arm. Add a soft ground shadow ellipse at (100,410).
- arm = the RIGHT arm (viewer's right) hanging straight down from the shoulder pivot (148,192): sleeve, forearm, hand. It is rotated around the pivot to gesture.
- head = hair-back (if any), ears, head ellipse with a radial/linear gradient, nose, cheek blush, hair front/cap/scarf. NO eyes, NO brows, NO mouth.
- front = optional extras drawn above the face (glasses, moustache ...). Empty string if none."""


def rig_body(c: dict, mode: str, palette: dict, fix_hint: str = "", prev: str = "") -> tuple[str, str]:
    fix = _fix(fix_hint, prev)
    user = f"""Draw ONE character from scratch as SVG code: the body parts of a rig that will be animated.
Character: {json.dumps({k: c.get(k) for k in ('name', 'role', 'look', 'tags')}, ensure_ascii=False)}
Art style: {MODES[mode]['look']}. Palette to harmonise with: {json.dumps(palette)}. Bangladeshi life: choose fitting clothes (lungi, panjabi, saree, hijab, school uniform, shirt ...).
{RIG_CONTRACT}
Quality: every part has a gradient or a darker shade for volume, at least 2 clothing details (folds, buttons, pattern, belt), 25-45 shapes in total, smooth <path> curves, round caps. Allowed tags: {ALLOWED_TAGS}. No text, no image, no style/class attributes. ids unique and short (a1, a2 ...).
Return JSON: {{"skin": "#hex skin colour", "hair": "#hex hair colour", "body": "<g>...</g>", "head": "<g>...</g>", "front": "<g>...</g> or empty string", "arm": "<g>...</g>", "head_pivot": [100, 162], "arm_pivot": [148, 192]}}{fix}"""
    return CODE_SYS, user


def rig_faces(c: dict, skin: str, hair: str, fix_hint: str = "", prev: str = "") -> tuple[str, str]:
    fix = _fix(fix_hint, prev)
    names = ", ".join(f'"{e}": "<g>...</g>"' for e in EMOTIONS)
    user = f"""Draw the FACE of this character from scratch as SVG code: 8 expressions, a talking mouth and a blink. They are drawn on top of a head that is an ellipse centred (100,112) rx 46 ry 54, canvas viewBox 0 0 200 420.
Character: {json.dumps({k: c.get(k) for k in ('name', 'role', 'look', 'tags')}, ensure_ascii=False)}. Skin {skin}, hair {hair}.
Face layout (keep it for EVERY expression, only the shapes change): eyes at (80,112) and (120,112) (white ellipse rx 9.5, dark pupil with a tiny white highlight); brows at y 94 (thick rounded strokes); mouth centre (100,142); the nose is already drawn.
Expressions to write: {', '.join(EMOTIONS)}. Make them clearly different and readable on a phone: happy = raised brows + smile with teeth; laughing = closed arched eyes + wide open mouth; surprised = huge eyes, high brows, round mouth; sad = inner brows up, frown, a tear; scared = tiny pupils, wavy mouth, sweat drop; angry = brows slanted down to the centre, tight mouth; thinking = eyes looking up-side, one brow raised, small mouth to one side; neutral = calm, slight smile.
'talk' = ONE open mouth (dark inside, tongue, teeth) centred (100,143), width about 24, drawn over the closed mouth while the character speaks. 'blink' = two skin-coloured ({skin}) eyelids covering both eyes with a lash line.
Each face 5-9 shapes. Allowed tags: {ALLOWED_TAGS}. ids unique and short.
Return JSON: {{"faces": {{{names}}}, "talk": "<g>...</g>", "blink": "<g>...</g>"}}{fix}"""
    return CODE_SYS, user


# ------------------------------------------------------------- stage 5: scene code ----
MINI = ("{\"background\": [{\"svg\": \"<defs><linearGradient id='s' x1='0' y1='0' x2='0' y2='1'><stop offset='0' stop-color='#7ec8f2'/><stop offset='1' stop-color='#fbe3b0'/></linearGradient>"
        "<radialGradient id='g'><stop offset='0' stop-color='#fff2a8'/><stop offset='1' stop-color='#fff2a8' stop-opacity='0'/></radialGradient></defs>"
        "<rect width='540' height='960' fill='url(#s)'/><circle cx='400' cy='170' r='120' fill='url(#g)'/><circle cx='400' cy='170' r='34' fill='#ffd95a'/>\", \"depth\": 0, \"anim\": {\"kind\": \"none\"}}, "
        "{\"svg\": \"<g fill='#fff'><ellipse cx='120' cy='140' rx='50' ry='15'/><ellipse cx='100' cy='130' rx='26' ry='16'/></g>\", \"depth\": 0.05, \"anim\": {\"kind\": \"drift\", \"amp\": 14, \"hz\": 0.1}}, ...3 more layers...], "
        "\"props\": [{\"svg\": \"<g>...200x200 drawing...</g>\", \"x\": 0.78, \"y\": 0.66, \"h\": 0.22, \"z\": \"back\", \"from\": 0.1, \"anim\": {\"kind\": \"sway\", \"deg\": 3}}], "
        "\"actors\": [{\"id\": \"c1\", \"enter\": \"slide_left\", \"gesture\": true, \"emotions\": [{\"at\": 0, \"emotion\": \"happy\"}, {\"at\": 0.6, \"emotion\": \"surprised\"}]}], "
        "\"cards\": [{\"title\": \"Bangla label\", \"value\": \"Bangla value\", \"color\": \"#3b6cf6\", \"meter\": 0.7, \"x\": 0.5, \"y\": 0.2, \"from\": 0.3}], "
        "\"camera\": {\"keys\": [{\"at\": 0, \"zoom\": 1.0, \"x\": 0.5, \"y\": 0.5}, {\"at\": 1, \"zoom\": 1.25, \"x\": 0.45, \"y\": 0.58}]}, "
        "\"fx\": {\"particles\": \"dust\", \"intensity\": 0.4, \"vignette\": 0.3, \"light\": \"warm\"}}")


def scene_code(mode: str, palette: dict, sb_scene: dict, mood: str, narration: str, cast_notes: list[dict], dur_hint: float,
               prev_scene_hint: str = "", fix_hint: str = "", prev: str = "") -> tuple[str, str]:
    fix = _fix(fix_hint, prev)
    m = MODES[mode]
    brief = {k: sb_scene.get(k) for k in ("intent", "place", "props", "graphic", "on_screen")}
    acts = [{"id": a["id"], "x": a["x"], "y": a["y"], "h": a["h"], "emotion": a.get("emotion")} for a in sb_scene.get("actors", [])]
    prev_line = f"Previous scene looked like: {prev_scene_hint} - make this one clearly different in light, place or camera." if prev_scene_hint else ""
    user = f"""Write ONE scene of a vertical (9:16) animated video, drawn entirely from scratch as SVG code. Characters are drawn separately (do NOT draw people); you paint the world around them and direct the acting, camera and effects.
Look: {m['look']}. Mood of the whole video: {mood}. Scene length about {dur_hint:.0f} s. Palette (use these hues as the base, add tints/shades): {json.dumps(palette)}
This scene: {json.dumps(brief, ensure_ascii=False)}
Actors already placed by the director (x,y = where the feet are, as fractions of the screen): {json.dumps(acts)}. Cast notes: {json.dumps(cast_notes, ensure_ascii=False)}
Narration/dialogue of the scene (Bangla, for meaning and emotion only; NEVER draw text into an svg): {narration[:420]}
{prev_line}

BACKGROUND (key 'background', 4-6 layers, canvas viewBox 0 0 540 960, everything inside 0..540 x 0..960). It must look RICH and cinematic, like a finished storybook / motion-graphics frame, never a flat colour with two shapes:
 layer 1 sky/wall: a <linearGradient> from the palette + a soft <radialGradient> light source (sun, moon, lamp, window glow);
 layer 2 sky details that move: clouds, stars, birds, dust (anim drift/flicker);
 layer 3 far: hills, skyline, mountains in HAZY lighter colours (depth 0.2);
 layer 4 mid: trees, houses, shelves, furniture with 3 tones each (light side, base, shadow) (depth 0.45, anim sway for plants);
 layer 5 ground: ground gradient, texture strokes, grass/floor lines, a path or a table, small stones/leaves (depth 0.7);
 layer 6 foreground framing (optional but great): dark soft shapes at the edges - leaves, a window frame, a doorway, grass tufts - that frame the scene and add depth (depth 0.95).
 Keep the area x 150..390, y 560..720 calm (the characters stand there) and the bottom 22% (y>750) low-contrast (subtitles). 50-100 shapes in total, with vector details: highlights, rim light, long shadows, lit windows, leaves, cracks, ripples, light rays, mist near the ground. Let LIGHT and COLOUR carry the feeling of the beat: warm golden light for heart, cold blue/green dim light with long shadows and mist for mystery and tension, bright saturated colour for the payoff. At most three <filter> with feGaussianBlur for glow / soft shadow / mist.
PROPS (key 'props', 0-6): draw each requested prop yourself on a 200x200 canvas (viewBox 0 0 200 200, object centred, ground at y=190), 10-25 shapes with shading; place with x,y (centre, fractions of the screen), h (height fraction 0.1-0.4), z 'back' (behind the actors) or 'front', from (0-0.9 = when it appears), anim.
ACTING (key 'actors'): per actor: enter ({', '.join(ENTERS)}), gesture true (the arm moves while the actor speaks), emotions = 2-4 keys {{at 0..1, emotion}} that follow the story beats of the narration, so the FACE changes during the scene (emotion one of: {', '.join(EMOTIONS)}). Never leave an actor on one expression for the whole scene.
INFO CARDS (key 'cards', only when graphic is cards; or key 'chart' {{kind bar|line, labels (<=6, Bangla), values}} when graphic is chart): short Bangla title (<=24 chars) and value, colour, meter 0-1, x 0.2-0.8, y 0.1-0.4, from.
CAMERA (key 'camera'): 2-4 keys {{at 0..1, zoom 1.0-1.4, x 0.35-0.65, y 0.35-0.65}}: a slow motivated move (push in on emotion, pull out to reveal, drift toward the important thing).
EFFECTS (key 'fx'): particles one of {', '.join(PARTICLES)}, intensity 0-1, vignette 0-0.6, light one of {', '.join(LIGHTS)}.
Animations 'anim' {{kind, amp, hz, deg, dist, delay, from}}: kind one of {', '.join(ANIMS)} (drift = slow horizontal loop, sway = rotate a little, bob/float = move up and down, flicker = opacity twinkle, pulse = scale, slide_in/wipe use 'from' left|right|up|down).
SVG rules: allowed tags only: {ALLOWED_TAGS}. No text, image, style, class, script, animate. Single quotes for attributes. ids unique and short. Paths: smooth curves (Q/C), one decimal at most.
Size: keep all svg together under about 9000 characters: rich but economical - detail through many small simple shapes and gradients, not through long paths.
Return JSON in this shape (shape only, do not copy the content): {MINI}{fix}"""
    return CODE_SYS, user


def _fix(fix_hint: str, prev: str) -> str:
    if not fix_hint:
        return ""
    return (f"\nYOUR PREVIOUS ANSWER WAS REJECTED. Fix exactly this and return the complete corrected JSON: {fix_hint}\n"
            f"Previous answer (shortened): {prev[:2200]}\n")
