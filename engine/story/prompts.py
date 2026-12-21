"""Every prompt of the engine. Instructions are English; the spoken / on-screen text is in the video language."""
from __future__ import annotations

import json

from ..languages import Language
from . import styles as BS

SYS_CODE = ("You are a senior 3D technical artist who writes Blender 4.2 Python (bpy) scene code from scratch for photorealistic explainer videos. "
            "You obsess over micro detail: bevelled edges, screws, grid lines, micro-circuits, surface bump and roughness variation. "
            "Return ONLY one ```python code block, nothing before or after it.")


SYS_CRITIC = ("You are a strict art director reviewing test frames of a vertical 3D video scene. Judge only what you SEE. "
              "Return ONLY one JSON object, no markdown fences. Never use the double-quote character inside string values.")


API_DOC = """K = toolkit (already imported; also given: bpy, math, Vector, Euler, bmesh). All sizes are metres, Z is UP, the floor is z=0, +Y is away from the default camera.
GEOMETRY (real dimensions, no scaling needed; loc=(x,y,z), rot=(deg,deg,deg); every call returns the object; parent=<object> attaches it):
 K.box(w,d,h,mat,loc,rot,name,bevel,parent)   w=X, d=Y, h=Z         K.cyl(r,h,mat,loc,rot,name,bevel,parent,seg)   K.cone(r1,r2,h,mat,...)
 K.sphere(r,mat,loc,rot,name,parent)          K.torus(R,r,mat,loc,rot)     K.plane(w,d,mat,loc)     K.light(kind,loc,energy,color,size,target)   target = (x,y,z) or an object. Rotate objects with obj.rotation_euler.x/y/z (there is no obj.rotation). K.tube([[x,y,z],...], r, mat)   (r = tube radius, 3rd arg is the material; no radius= keyword)  wire / trace / pipe / line chart
 K.group(name,loc,parent) -> empty used as a parent for a layer or a whole sub-assembly.   K.text('2 TB',size,mat,loc,rot)  Latin letters + digits ONLY (all other text is drawn by the overlay).
 K.model('plant',size=1.5,loc=(x,y,0)) -> a real CC0 Poly Haven model or None (ONLY names listed under ASSETS; if None build a primitive substitute).
MATERIALS (colours are '#rrggbb'):
 K.mat(color,metal,rough,coat,emit,emit_strength,alpha,micro,lines)   PBR. coat = clearcoat 0-1. lines=True adds glowing micro grid lines (use on boards, panels, screens).
 K.glow(color,strength=3)   self-lit; bloom turns it into a halo (LEDs, signals, active cells, edges).   K.glass(color,alpha,rough)
 K.surface(kind,color=None,scale=1.0)  kind: metal | concrete | soil | grass | rock | wood | water | plastic  -> real Poly Haven PBR maps when available, else procedural. Use it on large surfaces.
 K.emit(mat,strength)  animate a glow inside update() (pulse / switch on).
MICRO DETAIL (mandatory look; the engine also adds a bevel to every mesh and micro-bump + roughness variation to every material, but YOU must add the visible small parts):
 K.screws(obj,n=4)  slotted screws on the top face of a box.   K.circuit(parent,w,d,z,seed,density)  copper traces + SMD parts + gold vias on a plate whose top face is at height z.
 K.scatter(proto,count,area=(x0,y0,x1,y1),seed,scale=(0.8,1.25),z=0)  linked duplicates of one object (grass blades, rocks, cells, rivets, particles) - up to 600, cheap.
 Use: ribs, grooves (thin dark boxes), vents (rows of thin boxes), rivets, chamfers, labels (thin plates), cable tubes, small LEDs with K.glow. Never leave a plain empty block.
DATA / PEOPLE:
 K.bars(values,width,gap,height,colors,mat,loc) -> list of bars; animate with K.grow(bar,p) (p 0..1, stays on the floor).   K.figure(shirt,skin,loc,rot,scale) -> parts dict; K.pose(fig,arm_l,arm_r,head_tilt,lean,turn) degrees.
MOTION (stateless: call every frame with an absolute progress p = ctx.T('name')):
 K.explode(list_of_objects,gap=0.4,p,axis='z')   K.slide(obj,[dx,dy,dz],p)   f=K.flow([[x,y,z],...],count,size,color,speed,spread,seed) then f.update(ctx.t) every frame.
LIGHT: the stage already has world, HDRI/sky, key + rim lights and a floor. Extra: K.light('AREA'|'POINT'|'SPOT'|'SUN',loc,energy,color,size,target).  (W for area/point/spot, strength for sun.)
 K.studio_light(target=(0,0,0.9), key=1.0, fill=0.35, rim=1.1, hdri=0.5)  three-point studio rig (warm key + cool fill + accent rim) that REPLACES the default stage lights; call it once in build().
CINEMA (use them: they make the picture look like a film, not a diagram):
 K.xray(target=obj_or_list_or_None, color, opacity=0.1, rim=2.6) -> translucent X-RAY shell material: clear in the middle, glowing at the silhouette, so parts INSIDE stay visible. In update(): K.xray_fade(mat, p) with p = ctx.T('xray') (0 solid body -> 1 full X-ray).
 K.cutaway(obj, axis='y', offset=0.0, keep_negative=False) -> slices a mesh open (anatomical / mechanical cross-section; the cut follows the object when it moves).
 K.cam_rig(profile='hook'|'steady'|'impact'|'truck', dolly_zoom={'t0':0,'t1':2,'zoom':1.35}, track={'t0','t1','dx'}, shake=0.003, shake_hits=[0.05]) -> adds a dolly zoom / lateral truck / handheld shake / impact shake ON TOP of the director's camera (you still never create a camera).
 K.focus(anchor='name', fstop=1.8)  keep one anchor razor sharp (background falls off);  K.focus(keys=[(0,'a'),(3.0,'b')], rack=0.6) racks the focus from anchor a to anchor b.
HELPERS: K.rng(seed)->random.Random   K.smooth(a,b,x)   K.pulse(t,speed,phase)   K.lerp   K.clamp01   K.ease('inOut'|'out'|'in'|'soft',t)"""


RULES = """CONTRACT
- Python 3 code that defines  def build(ctx):  and  def update(ctx):  (module level only imports of math/mathutils/bpy/bmesh, nothing else). No open(), os, sys, random module, time, eval.
- build(ctx): create everything ONCE. ctx.palette = {bg, accent, accent2, ink}. Register every point the camera or a callout talks about:  ctx.anchor('exact_name', object, [dx,dy,dz])  (offset in the object's local space).
- update(ctx): ctx.t = seconds, ctx.T('track') = director value (usually 0..1). It must be a PURE function of ctx.t: ASSIGN absolute poses (obj.location.z = base + 0.3*ctx.T('explode')), never accumulate (+=), never keep counters.
  Keep what you need in module-level variables set in build() (e.g. S = {} at module level, S['stack'] = ...).
- Do NOT create or move a camera and do not create the world / floor: the director flies the camera to your anchors and the stage is built for you.
- Hero object about 3 x 3 x 2 m centred at the origin, standing on z=0 (or floating at z>=0.5 in an exploded view). Micro structures (cells, transistors, atoms) are built at 0.3-3 m: the director zooms in by distance.
- QUALITY BAR (photorealism): physically plausible PBR values (metal 0 or 1, rough 0.15-0.7, coat on glossy paint), bevelled edges everywhere (pass bevel= or let the engine bevel), emissive accents ONLY with K.glow / emit=, real surface kinds with K.surface for big areas, scale variety, imperfections (slightly different rotations, rng jitter), small parts everywhere.
- ULTRA-FINE DETAIL IS REQUIRED: at least 3 kinds of small parts per hero object (screws, vias / traces, vents, ribs, labels, rivets, cables, LEDs) and every zoom target (the anchors the camera looks at) must carry visible fine structure (grid lines with K.mat(lines=True), K.circuit, rows of tiny boxes). A viewer who freezes a frame and zooms must find craftsmanship, not blocks.
- EXPLAIN, don't decorate: when the narration says something opens / moves / flows / lights up, a tracked animation must show exactly that at that time.
- Performance: up to 2500 objects and 2.5 M triangles are allowed (the engine purges unused data and bevels only what fits), but use K.scatter / linked duplicates for repeats and seg <= 64. Up to 350 lines of code (aim for 120-300). Simplify rather than leave code unfinished.
- CINEMA: when the narration says "inside", "under the skin", "cross-section", "x-ray" or "opens", show it: K.xray on the outer shell + K.xray_fade driven by a track, K.cutaway for a sliced view, the hidden mechanism lit by a K.glow core, K.focus on the anchor the camera looks at."""


EXAMPLE = '''```python
S = {}

def build(ctx):
    P = ctx.palette
    body = K.group('body', (0, 0, 0.4)); S['layers'] = []
    kinds = [('#1a2330', 0.8, 0.30), ('#23415a', 0.7, 0.32), ('#1d4a42', 0.6, 0.35)]
    for i, (c, m, r) in enumerate(kinds):
        slab = K.box(2.2, 1.5, 0.09, K.mat(c, metal=m, rough=r, coat=0.5, lines=(i == 0), emit=P['accent']), (0, 0, i * 0.16), name='layer%d' % i, bevel=0.012, parent=body)
        K.screws(slab, 4)
        S['layers'].append(slab)
    K.circuit(S['layers'][1], 2.0, 1.3, 0.045, seed=3, density=1.2)
    for i in range(12):
        K.box(0.05, 0.05, 0.02, K.glow(P['accent'], 4), (-0.8 + i * 0.145, 0.62, 0.055), name='led', parent=S['layers'][2])
    ctx.anchor('top_layer', S['layers'][2], [0.5, 0.2, 0.05])
    ctx.anchor('cells', S['layers'][1], [0, 0, 0.06])
    S['flow'] = K.flow([[-0.9, 0.5, 0.9], [0, 0.7, 0.6], [0.9, 0.5, 0.9]], count=50, color=P['accent'])

def update(ctx):
    K.explode(S['layers'], gap=0.55, p=ctx.T('explode'))
    S['layers'][0].parent.rotation_euler.z = math.sin(ctx.t * 0.4) * 0.12
    S['flow'].update(ctx.t)
```'''


STYLE_CODE_HINT = {
    "zack_3d": "Zack D. Films look: a sealed hero object that turns X-RAY (K.xray shell + K.xray_fade(ctx.T('xray'))) and is sliced open (K.cutaway) to reveal the hidden anatomy / mechanism: nested layers, a glowing core (K.glow + K.emit pulse), ribs, pipes or vessels (K.tube) with K.flow particles, micro cells (K.scatter), screws / vias / circuits on every plate. Dark studio floor, K.studio_light three-point rig, K.focus on the part being explained, K.cam_rig(profile='impact') when something snaps or drops. Mechanical subjects: gears, pistons, rotors that turn as a pure function of ctx.t. Biological subjects: translucent organs, vessels with flowing particles, a heartbeat K.pulse. Every explanation is something you can SEE moving inside the object.",
    "tech": "Dark studio: precision hardware. Exploded view of real layers, micro-circuits, glowing traces, screws, vents, glass, brushed metal. Floor is a glossy black stage.",
    "nature": "Daylight outdoors: use K.surface('soil'|'grass'|'rock') for ground patches, K.scatter for grass / stones / plants (cones, spheres, thin boxes), K.model(...) for real plants or rocks if listed in ASSETS, water as K.surface('water') plane with low roughness. Cross-sections (a cut-away block of soil with roots, layers, water drops as K.flow) explain what the eye cannot see. Colours stay natural.",
    "data": "3-D infographic: K.bars / stacked blocks / rings (K.torus) / a K.tube line chart that grow with ctx.T('grow') (K.grow(bar,p) staggered per bar), bright clean colours with colour coding, glossy coat, thin base plate with K.screws + K.mat(lines=True) grid, one highlighted element that glows. Leave empty space above the objects for labels. Value labels as Latin digits with K.text only when helpful.",
    "story": "Emotional cinematic: a small believable place (a house with a lit window, a tree, a bench, a boat, a table with a cup) built from detailed primitives, K.figure for people with K.pose acting the feeling (slumped = lean/head_tilt, hopeful = arms up), warm K.light point lights as practicals (lantern, window glow), dust / rain / fireflies with K.flow, shallow focus. One meaningful prop per scene.",
}


def asset_hint(style: str, models: list[str]) -> str:
    kinds = list(BS.STYLES[style].get("textures", {}))
    s = "ASSETS available now: surfaces for K.surface: " + ", ".join(kinds + ["plastic", "wood"])
    s += ("; K.model names: " + ", ".join(models)) if models else "; no K.model names (build everything from primitives)"
    return s


def sys_json(lang: Language) -> str:
    return (f"You are one member of a {lang.name} video production team. Return ONLY one valid JSON object. No markdown fences, no commentary. "
            "Inside JSON string values NEVER use the double-quote character (use ‘ ’ or no quotes) and never put a line break inside a string. "
            "Never invent facts, numbers, names or quotes.")


def research(topic: str, lang: Language):
    return sys_json(lang), f"""Collect the facts for a short vertical video for a {lang.name}-speaking audience.
Topic: "{topic}"
Return JSON: {{"angle": "one true, SURPRISING angle that makes a person say wait, what? (English, one sentence)",
 "facts": [{{"claim": "short English claim", "confidence": "high|medium|low", "why_sure": "how a reader can verify it"}}],
 "avoid": ["common myths about this topic"]}}
Rules: 5-8 facts. Prefer surprising, human or counter-intuitive ones. Mark confidence high ONLY when certain. If unsure of a number, leave it out. Never make up sources."""


def classify(topic: str, lang: Language):
    return sys_json(lang), f"""Choose the visual style for a vertical {lang.name} 3D video about: "{topic}".
Styles:
- zack_3d: hook-driven "how it works INSIDE" explainers: anatomy, organs, cells, engines, devices, mechanisms, "what really happens when...", anything that can be shown as an X-ray / cross-section / cutaway -> dark studio, X-ray shells, dolly zoom. PREFERRED whenever a cut-away makes the idea clearer (this is the signature look)
- tech   : machines, electronics, how things work inside, engineering, space, software made tangible -> dark studio, exploded view, micro-zoom
- nature : farming, plants, weather, water, animals, geography, real places and events -> photorealistic daylight environment
- data   : statistics, rankings, comparisons, money, population, history in numbers -> 3D infographic and charts
- story  : an emotional human story, memory, struggle, hope, a moral tale -> warm cinematic scene with a figure
Return JSON: {{"style": "zack_3d|tech|nature|data|story", "why": "one short English sentence",
 "palette": {{"bg": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex"}},
 "hdri_words": ["2-4 English words describing the lighting environment"],
 "model_words": ["0-3 English nouns of real objects that should appear"]}}"""


ZACK_RULES = """ZACK-STYLE SHORTS RULES (mandatory for this look):
- 2-SECOND CURIOSITY HOOK: sentence one is at most 8 words, speakable in about 2 seconds, and opens a gap the viewer must close ("Your heart is not what you think.", "This tiny part decides everything."). It is shown over the SEALED hero object with a dolly-zoom.
- FAST EDUCATIONAL PACE: the whole narration is 30-40 seconds. Scenes of 2-3 short sentences, no filler, no repetition, one hard fact per scene, an unexpected comparison with every number. Every scene ends on a reason to keep watching.
- X-RAY STORYTELLING: in the 'show' field of each scene name the camera and cross-section move in English: "dolly-zoom on the sealed object", "shell turns X-ray", "slice opens a cross-section", "micro-zoom into the valve", "rack focus from the casing to the core", "exploded view". Scenes 2 to n-1 must each reveal a NEW hidden layer or mechanism.
- SEAMLESS LOOP: the LAST sentence is built to flow into the FIRST sentence when the video restarts. It must reuse the key noun or phrase of the hook and end open (or on a connecting word) so that "last sentence + hook" reads as one continuous thought, e.g. hook "Your heart is not what you think." -> last line "...and that is exactly why, deep down, your heart is". Never end with a goodbye, a question to the audience or a call to action.
- Write all of it in natural {lang}."""


def script(topic: str, rs: dict, n: int, wmin: int, wmax: int, style: str, lang: Language, lessons: str = ""):
    facts = [f for f in rs.get("facts", []) if str(f.get("confidence")) == "high"] or rs.get("facts", [])
    st = BS.STYLES[style]
    zack = ZACK_RULES.format(lang=lang.name) if st.get("loop") else ""
    last_rule = ("5. Short spoken lines, concrete comparisons, use ? ! ... so the voice acts. The LAST sentence is the LOOP LINE described below (no call to action, no question to the comments)."
                 if st.get("loop") else
                 "5. Short spoken lines, concrete comparisons, use ? ! ... so the voice acts. The last scene ends with ONE question for the comments.")
    return sys_json(lang), f"""Write a {n}-scene vertical {lang.name} ({lang.code}) 3D video with one narrator. Visual style: {st['label']}. Each scene shows ONE idea the viewer can SEE while listening.
Topic: "{topic}"
Angle: {rs.get('angle', '')}
Verified facts (use ONLY these as facts; never invent numbers): {json.dumps(facts, ensure_ascii=False)}
Myths to avoid: {json.dumps(rs.get('avoid', [])[:4], ensure_ascii=False)}

RETENTION (mandatory):
1. HOOK: the FIRST SENTENCE of scene 1 has at most {10 if not st.get('loop') else 8} words and starts inside a surprising picture or question. No greeting, no channel, no "in this video".
2. OPEN LOOP: the hook raises a question that is answered only in the last two scenes. Every earlier scene ends with a small reason to stay.
3. Story arc for this style: {st['arc']}.
4. Drama curve: curiosity -> tension -> surprise -> payoff. Where it fits: one exploded view and one deep zoom, each announced by the narration so picture and word land together.
{last_rule}
{zack}
HARD RULES: every narration, title, description, tag, thumbText and label is natural {lang.name}. In narration write numbers as {lang.name} WORDS, never digits. No emoji. Exactly {n} scenes, {wmin}-{wmax} words in total.
For each scene 'show' = ONE or TWO English sentences telling the 3D artist what is on screen (objects, which part moves / opens / lights up, camera, light). 'numbers' = 0-1 big on-screen figures from the facts.
Look to match: {st['scene_hint']}.
{lessons}
Return JSON: {{"hook": "exact first spoken sentence", "title": "max 70 chars", "description": "2-3 sentences", "tags": ["8-12 short tags"], "thumbText": "max 24 chars",
 "scenes": [{{"narration": "spoken text", "keywords": ["1-3 words copied exactly from the narration"], "show": "English visual brief", "numbers": [{{"value": 494513, "label": "unit/label"}}]}}]}}"""


def bible(topic: str, script_obj: dict, style: str, lang: Language):
    brief = [{"scene": i + 1, "narration": s["narration"], "show": s.get("show", "")} for i, s in enumerate(script_obj["scenes"])]
    return sys_json(lang), f"""Design the shared 3D world of this video so every scene (written separately) looks like the same place and subject.
Topic: "{topic}". Style: {BS.STYLES[style]['label']} - {BS.STYLES[style]['scene_hint']}. Scenes: {json.dumps(brief, ensure_ascii=False)}
Return JSON: {{"subject": "one English sentence: the hero object / place",
 "style": {{"palette": {{"bg": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex"}}, "mood": "one line about light and colour"}},
 "parts": [{{"name": "snake_case", "what": "what and where (English)", "size": "x*y*z metres (hero about 3x2x1)", "color": "#hex", "material": "metal|plastic|glass|emissive|matte|soil|grass|water|wood"}}],
 "scenes": [{{"focus": "part names shown", "shot": "overview|exploded|flow|micro|wide|close|chart"}}]}}
Rules: 4-9 parts, physically plausible, real layer order. Exactly {len(brief)} entries in scenes."""

def director(i: int, n: int, topic: str, narration: str, words: list[str], show: str, numbers: list, bible_obj: dict, dur: float, style: str, lang: Language):
    idx = " ".join(f"{k}:{w}" for k, w in enumerate(words))
    parts = [p.get("name") for p in bible_obj.get("parts", [])]
    user = f"""You are the director of scene {i + 1}/{n} of a 3D explainer about "{topic}". The scene lasts {dur:.1f} s. Everything on screen must appear exactly when the narrator says it.
Narration word index (use these numbers in 'at'): {idx}
Visual brief: {show}
Scene focus in the shared 3D world: {json.dumps(bible_obj.get('scenes', [{}] * n)[i] if i < len(bible_obj.get('scenes', [])) else {}, ensure_ascii=False)}
Parts that exist: {parts}
Figures to show if natural: {json.dumps(numbers, ensure_ascii=False)}

Return JSON (times are word indexes or a {lang.name} substring of a word; never invent a time):
{{"camera": [{{"at": 0, "look": "anchor_name", "dist": 4.5, "az": 25, "el": 20, "fov": 35, "e": "inOut"}}, ...],
 "tracks": {{"explode": [{{"at": 0, "v": 0}}, {{"at": 6, "v": 1}}]}},
 "callouts": [{{"anchor": "anchor_name", "title": "{lang.name} label, max 4 words", "sub": "{lang.name} one short line (optional)", "n": 1, "from": 7, "to": 11, "side": "right"}}],
 "counters": [{{"value": 494513, "count": true, "label": "{lang.name} unit", "from": 3, "to": 8, "y": 0.18}}  or  {{"text": "2027 written in the video language digits", "label": "...", "from": 2, "to": 6}}],
 "anchors": ["every_anchor_name_you_use"]}}
Rules:
- camera: 3-5 keys. The camera orbits around the anchor named in 'look' (az = degrees around it, el = elevation, dist = distance in scene units; the whole object is about 2 units wide). For a micro zoom move dist from ~4 down to 0.3-0.9 on a small part; to pull back, go up again. Start wide, end on the idea of the scene. A key at the word where the narration changes topic.
- tracks: 1-3 named progress curves (0..1) the artist will animate: e.g. explode (parts separate), flow (particles visible/speed), glow, open, power. Names are snake_case English. Start each at 0 at a word BEFORE its moment and reach 1 on the word that triggers it (the verb that triggers the action).
- callouts: 1-3, each pins a {lang.name} label (title <= 4 words, clear and exact) with a thin leader line to a named anchor, shown while that word is spoken ('from' = first word, 'to' = last word). 'n' numbers them 1,2,3 when they form a sequence.
- BENCHMARK LOOK: in an 'exploded' shot name 2-3 layers with callouts (1,2,3) so each layer is labelled while it is spoken; in an 'overview' shot a callout may mark the real size; in a 'micro' shot the camera must end at dist 0.3-0.9 on a small part (a deep zoom, not a slight push-in) with one callout naming what it is and a 'sub' with the exact figure. Never leave a scene with zero callouts unless it only shows a big counter.
- counters: a big number or year only when the narration says it; value is a plain number; 'count': true makes it count up.
- anchors: snake_case English names (a-z, 0-9, _), max 6 in total, each is a real part of the object that the artist will mark. Use the part names above where possible.
- {lang.name} text must be correct, natural and short."""
    user += (f"\n\nSTYLE NOTE ({style}): {BS.STYLES[style]['label']}. az/el in degrees. For nature/story use slower wider moves (dist 3-9, el 5-18) with one close-up; "
             "for data keep el 12-30 and push in on the highlight; for tech use a deep micro-zoom (dist 0.3-0.9) and exploded views.")
    if style == "zack_3d":
        user += ("\nZACK NOTE: " + ("FIRST SCENE: the first 2 seconds show the SEALED hero from outside (the pipeline adds a dolly-zoom on top), so keep the camera at dist 4-5, el 12-20 until the hook is spoken; "
                 if i == 0 else "") +
                 "name an 'xray' track (0 -> 1: the shell turns translucent) and an 'explode' or 'cutaway' track; start the X-ray at the verb that reveals the inside. "
                 "Use fov keys for drama: 28-32 for a tight micro shot, 40-50 for a wide reveal; 'roll' of 3-6 degrees on the surprise word. "
                 "Camera path: wide sealed -> push to the shell -> through the cut-away to the hidden part -> micro-zoom (dist 0.3-0.9) -> pull back. "
                 "Every scene ends on a callout with the exact figure.")
    return sys_json(lang), user


def scene_code(topic, i, n, narration, show, bible_obj, d, dur, style, hint, lang: Language, fix="", prev="", lessons="", reference=""):
    callouts = {c["anchor"]: f'{c["title"]} {c.get("sub") or ""}'.strip() for c in d["callouts"]}
    anchors = [{"name": a, "meaning": callouts.get(a, "camera focus / part of the object")} for a in d["requiredAnchors"]]
    cams = [f'{k["t"]:.1f}s look at {k["look"]} dist {k["dist"]}' for k in d["camera"]]
    trk = [{"name": k, "curve": [f'{x["t"]:.1f}s -> {x["v"]}' for x in v]} for k, v in d["tracks"].items()]
    compact = {"subject": bible_obj.get("subject"), "palette": bible_obj.get("style", {}).get("palette"), "parts": bible_obj.get("parts"),
               "this_scene": (bible_obj.get("scenes") or [{}] * n)[i] if i < len(bible_obj.get("scenes", [])) else {}}
    fixblock = ""
    if fix:
        fixblock = (f"\n\nYOUR PREVIOUS CODE WAS REJECTED. Fix every problem below, keep everything that works, and return the COMPLETE corrected code.\n"
                    f"PROBLEMS:\n{fix}\nPREVIOUS CODE:\n```python\n{prev[:16000]}\n```")
    user = f"""Write the 3D scene {i + 1}/{n} of a video about "{topic}" ({dur:.1f} s). Style: {style} - {STYLE_CODE_HINT[style]}
Narration ({lang.name}, for meaning): {narration}
What must be seen: {show}
Shared world (keep parts, colours and layer order identical across scenes): {json.dumps(compact, ensure_ascii=False)}
{hint}

THE DIRECTOR ALREADY DECIDED (your code must satisfy this exactly):
- Anchors you MUST register with ctx.anchor(name, ...) (put each on the real part it means): {json.dumps(anchors, ensure_ascii=False)}
- Tracks you MUST read with ctx.T(name) in update() and use to animate (0 -> 1 curves): {json.dumps(trk)}
- Camera plan (so put real fine detail where it will zoom): {cams}

{RULES}

{API_DOC}

Complete working example of the format (different subject):
{EXAMPLE}
{lessons}
{reference}
{fixblock}"""
    return SYS_CODE, user


def critic(i: int, n: int, topic: str, show: str, style: str, d: dict, issues_pre: list[str], lang: Language):
    callouts = [f'{c["title"]}' for c in d.get("callouts", [])]
    user = f"""These are {3} test frames (early, middle, late moment) of scene {i + 1}/{n} of a video about "{topic}", {style} style, 9:16 vertical, WITH the final {lang.name} callout labels / big numbers / subtitle bar composited on top.
The scene was supposed to show: {show}
Expected on-screen labels: {json.dumps(callouts, ensure_ascii=False)}
Automatic pixel checks already found: {json.dumps(issues_pre, ensure_ascii=False) if issues_pre else 'nothing'}
Judge strictly as a picky art director. Look for: too dark / flat / washed out; the hero object missing, tiny, cut by the frame or floating oddly; blocky plain objects without fine detail (no bevels, screws, grid lines, texture); overlapping or cut-off text; labels that cover the important part; unlit or blank areas; objects intersecting wrongly; unrealistic materials; the subject not matching the brief.
Return JSON: {{"ok": true|false, "score": 0-10, "problems": [{{"type": "dark|flat|missing_subject|cut_off|text_overlap|plain_blocks|wrong_content|clutter|blown_out", "detail": "what you see, max 18 words", "fix": "concrete code-level change for the artist, max 25 words"}}]}}
ok = true only if score >= 7 and there is no 'dark', 'missing_subject', 'cut_off' or 'blown_out' problem. Max 4 problems."""
    return SYS_CRITIC, user


def thumbnail(topic: str, title: str, draft: str, briefs: list[dict], lang: Language):
    return sys_json(lang), f"""You are a YouTube thumbnail designer. Video: "{title}" about "{topic}". Draft headline: "{draft}".
Scenes with their 3D render quality score: {json.dumps(briefs, ensure_ascii=False)}
Pick the most curiosity-raising, visually strong scene and write an honest headline.
Return JSON: {{"headline": "{lang.name}, 2-5 words, max 24 chars", "scene": 1, "moment": 0.5, "side": "left|right", "accent": "#hex high contrast"}}"""


def creative_brain_context(style_dna: dict | None = None, character_lock: dict | None = None, winning_patterns: str = "") -> str:
    """Optional prompt block carrying locked Style DNA, Character Lock, and winning patterns from Creative Brain."""
    parts = []
    if style_dna:
        parts.append("LOCKED STYLE DNA: " + json.dumps(style_dna, ensure_ascii=False))
    if character_lock:
        parts.append("CHARACTER LOCK (keep consistent across every scene): " + json.dumps(character_lock, ensure_ascii=False))
    if winning_patterns:
        parts.append(winning_patterns.strip())
    return "\n".join(parts)
