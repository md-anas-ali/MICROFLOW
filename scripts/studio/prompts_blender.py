"""Prompts of the universal Blender 3D engine (mode "universal3d"). English instructions, Bangla output. JSON for plans, ONE ```python block for code.

Keep API_DOC in sync with Kit in blender_runner.py (tests/studio/test_blender_engine.py checks that every K.<name> documented here exists there).
"""
from __future__ import annotations

import json

from . import blender_styles as BS
from . import prompts3d
from .prompts3d import SYS_JSON

SYS_CODE = ("You are a senior 3D technical artist who writes Blender 4.2 Python (bpy) scene code from scratch for photorealistic explainer videos. "
            "You obsess over micro detail: bevelled edges, screws, grid lines, micro-circuits, surface bump and roughness variation. "
            "Return ONLY one ```python code block, nothing before or after it.")

SYS_CRITIC = ("You are a strict art director reviewing test frames of a vertical 3D video scene. Judge only what you SEE. "
              "Return ONLY one JSON object, no markdown fences. Never use the double-quote character inside string values.")

API_DOC = """K = toolkit (already imported; also given: bpy, math, Vector, Euler, bmesh). All sizes are metres, Z is UP, the floor is z=0, +Y is away from the default camera.
GEOMETRY (real dimensions, no scaling needed; loc=(x,y,z), rot=(deg,deg,deg); every call returns the object; parent=<object> attaches it):
 K.box(w,d,h,mat,loc,rot,name,bevel,parent)   w=X, d=Y, h=Z         K.cyl(r,h,mat,loc,rot,name,bevel,parent,seg)   K.cone(r1,r2,h,mat,...)
 K.sphere(r,mat,loc,rot,name,parent)          K.torus(R,r,mat,loc,rot)     K.plane(w,d,mat,loc)     K.tube([[x,y,z],...],radius,mat)  wire / trace / pipe / line chart
 K.group(name,loc,parent) -> empty used as a parent for a layer or a whole sub-assembly.   K.text('2 TB',size,mat,loc,rot)  Latin letters + digits ONLY (Bangla is drawn by the overlay).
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
- Performance (CPU render): < 900 objects, < 1.2 M triangles, use K.scatter / linked duplicates for repeats, seg <= 48. 70-200 lines. Simplify rather than leave code unfinished."""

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


# ---------------------------------------------------------------------- classify (auto-director) ----
def classify(topic: str) -> tuple[str, str]:
    user = f"""Choose the visual style for a vertical Bangla 3D video about: "{topic}".
Styles:
- tech   : machines, electronics, how things work inside, engineering, space hardware, software made tangible  -> dark studio, exploded view, micro-zoom
- nature : farming, plants, weather, water, animals, geography, real-world places and events, health of the environment -> photorealistic daylight environment
- data   : statistics, rankings, comparisons, money, population, history in numbers -> 3D infographic and charts
- story  : an emotional human story, memory, struggle, hope, childhood, a moral tale -> warm cinematic scene with a figure
Return JSON: {{"style": "tech|nature|data|story", "why": "one short English sentence",
 "palette": {{"bg": "#hex", "accent": "#hex", "accent2": "#hex", "ink": "#hex"}},
 "hdri_words": ["2-4 English words describing the lighting environment: e.g. studio / overcast field / sunset / night"],
 "model_words": ["0-3 English nouns of real objects that should appear (plant, tractor, house, rock, tree...)"]}}
Palette: tech = near-black bg + one glowing accent; nature = natural sky blue / leaf green accents; data = deep navy bg + bright accents; story = warm amber accents."""
    return SYS_JSON, user


# -------------------------------------------------------------------------------------- script ----
def script(topic: str, rs: dict, n: int, wmin: int, wmax: int, style: str) -> tuple[str, str]:
    facts = [f for f in rs.get("facts", []) if str(f.get("confidence")) == "high"] or rs.get("facts", [])
    st = BS.STYLES[style]
    user = f"""Write a {n}-scene vertical Bangla (bn-BD) 3D video: one narrator, no characters speaking. Visual style: {st['label']}. Each scene shows ONE idea that the viewer can SEE in a photorealistic 3D picture while listening.
Topic: "{topic}"
Angle: {rs.get('angle', '')}
Verified facts (use ONLY these as facts; never invent numbers): {json.dumps(facts, ensure_ascii=False)}
Myths to avoid: {json.dumps(rs.get('avoid', [])[:4], ensure_ascii=False)}

HOW:
1. Scene 1 hook: the FIRST SENTENCE of scene 1 (up to its first ? ! or ।) has at most 9 words and starts inside a surprising picture or question. Never a greeting, never the channel, never "আজকের ভিডিওতে".
2. Story arc for this style: {st['arc']}.
3. Short spoken lines (4-9 words per sentence), one new idea per scene, concrete comparisons, a question now and then (? ! ... make the voice act). The last scene ends with ONE question for the comments.
4. In the spoken text write numbers as Bengali WORDS, never digits. No English letters, no emoji.
5. Exactly {n} scenes, {wmin}-{wmax} words in total.
For each scene give 'show': ONE or TWO English sentences telling the 3D artist what must be on screen while this is said (which objects, which part moves / opens / grows / lights up, where the camera goes, what the light is like), and 'numbers': 0-1 big on-screen figures from the verified facts.
Look to match: {st['scene_hint']}.
Return JSON: {{"hook": "exact first spoken line", "title": "Bangla title, max 70 chars", "description": "Bangla, 2-3 sentences", "tags": ["8-12 short tags"], "thumbText": "Bangla, max 24 chars",
 "scenes": [{{"narration": "Bangla spoken text", "keywords": ["1-3 words copied exactly from the narration"], "show": "English visual brief", "numbers": [{{"value": 494513, "label": "Bangla unit/label"}}]}}]}}"""
    return SYS_JSON, user


def bible(topic: str, script_obj: dict, style: str) -> tuple[str, str]:
    brief = [{"scene": i + 1, "narration": s["narration"], "show": s.get("show", "")} for i, s in enumerate(script_obj["scenes"])]
    user = f"""Design the shared 3D world of this video so that every scene (written separately by an artist) looks like the same place and subject.
Topic: "{topic}". Style: {BS.STYLES[style]['label']} - {BS.STYLES[style]['scene_hint']}. Scenes: {json.dumps(brief, ensure_ascii=False)}
Return JSON: {{"subject": "one English sentence: what the hero object / place is",
 "style": {{"palette": {{"bg": "#hex", "accent": "#hex glow colour", "accent2": "#hex warm highlight", "ink": "#hex"}}, "mood": "one line about light and colour"}},
 "parts": [{{"name": "snake_case", "what": "what it is and where (English)", "size": "x*y*z in metres (hero about 3 x 2 x 1)", "color": "#hex", "material": "metal|plastic|glass|emissive|matte|soil|grass|water|wood"}}],
 "scenes": [{{"focus": "which parts / structure this scene shows (use part names)", "shot": "overview|exploded|flow|micro|wide|close|chart"}}]}}
Rules: 4-9 parts, physically plausible, real layer order. Exactly {len(brief)} entries in scenes."""
    return SYS_JSON, user


def director(i, n, topic, narration, words, show, numbers, bible_obj, dur, style: str):
    sysm, user = prompts3d.director(i, n, topic, narration, words, show, numbers, bible_obj, dur)
    user += (f"\n\nSTYLE NOTE ({style}): {BS.STYLES[style]['label']}. Camera units are metres, az/el in degrees (az 0 = looking from the front, +az orbits to the right). "
             "For 'nature' and 'story' use slower, wider moves (dist 3-9) with a low eye-level (el 5-18) and one close-up at the emotional / explanatory moment; "
             "for 'data' keep el 12-30 and push in on the highlighted element; for 'tech' keep the deep micro-zoom (dist 0.3-0.9). "
             "Track names are free (explode, grow, open, flow, glow, rain, power...): name what the artist must animate.")
    return sysm, user


def scene_code(topic, i, n, narration, show, bible_obj, d, dur, style, hint, fix="", prev=""):
    callouts = {c["anchor"]: f'{c["title"]} {c.get("sub") or ""}'.strip() for c in d["callouts"]}
    anchors = [{"name": a, "meaning": callouts.get(a, "camera focus / part of the object")} for a in d["requiredAnchors"]]
    cams = [f'{k["t"]:.1f}s look at {k["look"]} dist {k["dist"]}' for k in d["camera"]]
    trk = [{"name": k, "curve": [f'{x["t"]:.1f}s -> {x["v"]}' for x in v]} for k, v in d["tracks"].items()]
    compact = {"subject": bible_obj.get("subject"), "palette": bible_obj.get("style", {}).get("palette"), "parts": bible_obj.get("parts"),
               "this_scene": (bible_obj.get("scenes") or [{}] * n)[i] if i < len(bible_obj.get("scenes", [])) else {}}
    fixblock = ""
    if fix:
        fixblock = (f"\n\nYOUR PREVIOUS CODE WAS REJECTED. Fix every problem below, keep everything that works, and return the COMPLETE corrected code.\n"
                    f"PROBLEMS:\n{fix}\nPREVIOUS CODE:\n```python\n{prev[:9000]}\n```")
    user = f"""Write the 3D scene {i + 1}/{n} of a video about "{topic}" ({dur:.1f} s). Style: {style} - {STYLE_CODE_HINT[style]}
Narration (Bangla, for meaning): {narration}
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
{fixblock}"""
    return SYS_CODE, user


# ------------------------------------------------------------------------------ vision critic ----
def critic(i: int, n: int, topic: str, show: str, style: str, d: dict, issues_pre: list[str]) -> tuple[str, str]:
    callouts = [f'{c["title"]}' for c in d.get("callouts", [])]
    user = f"""These are {3} test frames (early, middle, late moment) of scene {i + 1}/{n} of a video about "{topic}", {style} style, 9:16 vertical, WITH the final Bangla callout labels / big numbers / subtitle bar composited on top.
The scene was supposed to show: {show}
Expected on-screen labels: {json.dumps(callouts, ensure_ascii=False)}
Automatic pixel checks already found: {json.dumps(issues_pre, ensure_ascii=False) if issues_pre else 'nothing'}
Judge strictly as a picky art director. Look for: too dark / flat / washed out; the hero object missing, tiny, cut by the frame or floating oddly; blocky plain objects without fine detail (no bevels, screws, grid lines, texture); overlapping or cut-off text; labels that cover the important part; unlit or blank areas; objects intersecting wrongly; unrealistic materials; the subject not matching the brief.
Return JSON: {{"ok": true|false, "score": 0-10, "problems": [{{"type": "dark|flat|missing_subject|cut_off|text_overlap|plain_blocks|wrong_content|clutter|blown_out", "detail": "what you see, max 18 words", "fix": "concrete code-level change for the artist, max 25 words"}}]}}
ok = true only if score >= 7 and there is no 'dark', 'missing_subject', 'cut_off' or 'blown_out' problem. Max 4 problems."""
    return SYS_CRITIC, user
