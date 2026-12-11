"""Prompts of the 100% procedural 3D explainer (written for Gemini 2.5 Flash, with Llama-3.3-70B / Cerebras as backup).
English instructions, Bangla output. JSON for plans, ONE ```js block for code (code inside JSON strings breaks too often)."""
from __future__ import annotations

import json

from .prompts_lib import BORING_OPENERS  # noqa: F401  (re-exported for the validator)

SYS_JSON = ("You are one member of a Bangla science-explainer video team. Return ONLY one valid JSON object. No markdown fences, no commentary. "
            "Inside JSON string values NEVER use the double-quote character (use ‘ ’ or no quotes) and never put a line break inside a string. "
            "Never invent facts, numbers, names or quotes.")
SYS_CODE = ("You are a senior real-time 3D technical artist who writes Three.js (r169) code from scratch for explainer videos. "
            "No external assets exist: no images, models, fonts or URLs. Return ONLY one ```js code block, nothing before or after it.")

# Keep in sync with video_engine/src/three3d/kit.mjs (tests/studio/test_scene3d.py checks this).
API_DOC = """K = procedural toolkit (all in code):
 K.studio(scene,{key,keyI,rim,rimI,floor:true,floorColor,floorY:-0.6})  key light+soft shadows+rim light+fill+reflective floor. CALL ONCE in build.
 K.mat({color,metal,rough,clearcoat,emissive,glow,opacity,map,bump,env})  PBR material.   K.glass(color,opacity)
 K.glow(color,intensity=2.5)  self-lit material -> the bloom pass turns it into a halo (use for LEDs, signals, active cells, edges).
 K.rbox(w,h,d,r)  rounded box (thin axis = z).   K.slab(w,t,d,r)  flat plate in XZ, thickness t along Y (layers of an exploded view).
 K.mesh(geo,mat,{pos:[x,y,z],rot:[x,y,z],scale,cast,receive,name})  -> Mesh with shadows on.
 K.instanced(geo,mat,count,(i,dummy,rand)=>{dummy.position.set(..);dummy.scale.set(..); return '#hex' /*optional colour*/},seed)  thousands of copies, one draw call.
 K.tube([[x,y,z],...],radius,mat)  wire/trace/channel.   K.beam(pts,color,intensity,radius)  glowing line.
 K.tex(w,h,(g,w,h)=>{canvas2d drawing},{repeat:[u,v]})  K.noiseTex(base,amount,seed)  K.gridTex(line,bg,cells)  K.circuitTex(seed,substrate,copper)  K.gradTex(c1,c2,angle)  K.textTex('2 TB',{color,bg,size})  (Latin/digits only; Bangla text is drawn by the callout overlay).
 K.explode(group,{axis:'y',gap:0.3,p:0..1,from:'bottom'|'center'})  pushes group.children apart (stateless, call every frame).   K.slide(obj,[dx,dy,dz],p)  moves a lid away (stateless).
 K.flow([[x,y,z],...],{count,size,color,speed,spread,seed}) -> {object,update(t)}  glowing particles travelling along a path (electrons, signal, data, water). scene.add(f.object); f.update(ctx.t) every frame.
 K.cloud(count,(i,rand)=>[x,y,z],{size,color})  static glowing points.
 K.rng(seed)->()=>0..1   K.smooth(a,b,x)  K.pulse(t,speed,phase)  K.lerp  K.clamp01  K.ease.inOut/out/in(t)
 THREE.* is the normal Three.js (Group, Mesh, CylinderGeometry, SphereGeometry, TorusGeometry, LatheGeometry, ExtrudeGeometry, BoxGeometry, Color, Vector3, PointLight, SpotLight ...)."""

RULES = """CONTRACT
- Your code is the BODY of a function (THREE, K). It must define build(ctx) and update(ctx) and END with:  return { build, update };
- build(ctx): create everything once. ctx = {THREE,K,scene,palette,anchor,dur}. Add objects with ctx.scene.add(...).
  Register every point the narration/camera talks about:  ctx.anchor('exact_name', object3D_or_[x,y,z], [offx,offy,offz])  (offset is in the object's local space).
- update(ctx): ctx.t = seconds, ctx.T('track') = director value (usually 0..1). It must be a PURE function of ctx.t: ASSIGN absolute poses every call
  (obj.position.y = base + 0.3*ctx.T('explode')). NEVER accumulate (+=), never keep a running counter.
- Do NOT move the camera and do not create one; the director flies it to your anchors. Never use Math.random / Date / document / window / fetch / setTimeout (use K.rng(seed)).
- World: Y up, floor at y=-0.6, the hero object fits in about 3 x 2 x 3 units centred near the origin. Each scene is its own world: build micro-structures
  (cells, transistors, atoms) at a comfortable size (0.5-3 units) - the director zooms in by distance. Parts that are zoomed on need real detail (bevels, grooves, texture).
- REALISM: bevelled edges (K.rbox/K.slab), PBR materials (metal 0.5-1, rough 0.2-0.5, clearcoat), emissive accents with K.glow so bloom has something to light,
  procedural textures (K.circuitTex/K.noiseTex/K.gridTex), every mesh casts and receives shadows, gentle idle motion so the picture is never frozen.
- EXPLAIN, don't decorate: when the narration says something opens / moves / flows / lights up, a tracked animation must show exactly that at that time.
  Exploded view = group of layers + K.explode(group,{p:ctx.T('explode')}). Flow = K.flow along the real path. Zoom = the director's camera, so put detail where it will look.
- Performance: < 400k triangles, < 300 separate meshes (use K.instanced for repeats), no per-frame allocation of big arrays. 70-170 lines of code. Simplify rather than leave code unfinished."""

EXAMPLE = """```js
function build(ctx) {
  K.studio(ctx.scene, { rim: ctx.palette.accent });
  const stack = new THREE.Group(); ctx.scene.add(stack);
  const cols = ['#1b2430', '#25405a', '#1f4d46'];
  cols.forEach((c, i) => {
    const slab = K.mesh(K.slab(1.7, 0.1, 1.1, 0.05), K.mat({ color: c, metal: 0.7, rough: 0.3, clearcoat: 0.5, map: i === 0 ? K.circuitTex(4) : null }), { pos: [0, i * 0.13, 0], name: 'layer' + i });
    slab.add(K.mesh(K.slab(1.71, 0.012, 1.11, 0.02), K.glow(ctx.palette.accent, 2.4), { pos: [0, -0.035, 0], cast: false }));
    stack.add(slab);
  });
  const cells = K.instanced(new THREE.BoxGeometry(0.06, 0.02, 0.06), K.mat({ color: '#9fb4c8', metal: 1, rough: 0.25 }), 120,
    (i, d) => d.position.set(-0.5 + (i % 12) * 0.09, 0.07, -0.3 + Math.floor(i / 12) * 0.09));
  stack.children[1].add(cells);
  ctx.anchor('top_layer', stack.children[2], [0.3, 0.06, 0]);
  ctx.anchor('cells', stack.children[1], [0, 0.1, 0]);
  const flow = K.flow([[-0.8, 0.5, 0.4], [0, 0.7, 0], [0.8, 0.5, -0.4]], { count: 60, color: ctx.palette.accent });
  ctx.scene.add(flow.object);
  ctx.scene.userData.s = { stack, flow };
}
function update(ctx) {
  const { stack, flow } = ctx.scene.userData.s;
  K.explode(stack, { gap: 0.45, p: ctx.T('explode') });
  stack.rotation.y = Math.sin(ctx.t * 0.4) * 0.15;
  flow.object.visible = ctx.T('explode') > 0.6;
  flow.update(ctx.t);
}
return { build, update };
```"""


def script(topic: str, rs: dict, n: int, wmin: int, wmax: int) -> tuple[str, str]:
    facts = [f for f in rs.get("facts", []) if str(f.get("confidence")) == "high"] or rs.get("facts", [])
    user = f"""Write a {n}-scene vertical Bangla (bn-BD) 3D EXPLAINER: one narrator, no characters. Each scene explains ONE idea that a viewer can SEE in a 3D model
(an object, its layers, how something flows, what is inside when we zoom in). The viewer must understand the topic by watching the picture while listening.
Topic: "{topic}"
Angle: {rs.get('angle', '')}
Verified facts (use ONLY these as facts; do not invent numbers): {json.dumps(facts, ensure_ascii=False)}
Myths to avoid: {json.dumps(rs.get('avoid', [])[:4], ensure_ascii=False)}

HOW:
1. Scene 1 hook: the FIRST SENTENCE of scene 1 (up to its first ? ! or ।) has at most 9 words, then more sentences may follow and starts inside a surprising picture or question. Never a greeting, never the channel, never "আজকের ভিডিওতে".
2. Build like a journey from outside to inside: whole object -> open it (exploded view) -> a part -> zoom deep into the smallest part -> what happens there (signal / particles) -> zoom back out to the big number or the payoff.
3. Short spoken lines (4-9 words per sentence), one new idea per scene, concrete comparisons, a question now and then (? ! ... make the voice act). Last scene ends with ONE question for the comments.
4. In the spoken text write numbers as Bengali WORDS, never digits. No English letters, no emoji.
5. Exactly {n} scenes, {wmin}-{wmax} words in total.
6. QUALITY BENCHMARK (the best video of this channel, the microSD explainer): it shows the WHOLE hero object first with its real size marked, then a close-up, then an EXPLODED VIEW whose layers are each named on screen, then a DEEP ZOOM into one tiny part (the numbers get unbelievable there: show the scale, e.g. a width in micrometres), then a macro shot of what happens inside (light / signal / particles), then a big number or year, and finally pulls back to the hero object with a human comparison (e.g. a whole city inside your pocket). Follow that arc: every scene's 'show' must name the exact part, the camera move (wide -> close -> macro) and whether the object opens (exploded) in that scene.
For each scene give 'show': ONE or TWO English sentences telling the 3D artist what must be on screen while this is said (which object, which part moves or opens, where the camera goes, which particles flow), and 'numbers': 0-1 big on-screen figures from the verified facts.
Return JSON: {{"hook": "exact first spoken line", "title": "Bangla title, max 70 chars", "description": "Bangla, 2-3 sentences", "tags": ["8-12 short tags"], "thumbText": "Bangla, max 24 chars",
 "scenes": [{{"narration": "Bangla spoken text", "keywords": ["1-3 words copied exactly from the narration"], "show": "English visual brief", "numbers": [{{"value": 494513, "label": "Bangla unit/label"}}]}}]}}"""
    return SYS_JSON, user


def bible(topic: str, script_obj: dict) -> tuple[str, str]:
    brief = [{"scene": i + 1, "narration": s["narration"], "show": s.get("show", "")} for i, s in enumerate(script_obj["scenes"])]
    user = f"""Design the ONE 3D subject that all scenes of this video show, so every scene (written separately by an artist) looks like the same world.
Topic: "{topic}". Scenes: {json.dumps(brief, ensure_ascii=False)}
Return JSON: {{"subject": "one English sentence: what the hero object is",
 "style": {{"palette": {{"bg": "#hex very dark background", "accent": "#hex glow colour", "accent2": "#hex warm highlight", "ink": "#hex"}}, "mood": "one line about light and colour"}},
 "parts": [{{"name": "snake_case", "what": "what it is and where (English)", "size": "x*y*z in scene units (whole object about 1.8 x 0.3 x 1.2)", "color": "#hex", "material": "metal|plastic|glass|emissive|matte"}}],
 "scenes": [{{"focus": "which parts / structure this scene shows (use part names)", "shot": "overview|exploded|flow|micro"}}]}}
Rules: 4-9 parts, physically plausible, real layer order from top to bottom. Exactly {len(brief)} entries in scenes. Dark, cinematic palette (bg nearly black-teal)."""
    return SYS_JSON, user


def director(i: int, n: int, topic: str, narration: str, words: list[str], show: str, numbers: list, bible_obj: dict, dur: float) -> tuple[str, str]:
    idx = " ".join(f"{k}:{w}" for k, w in enumerate(words))
    parts = [p.get("name") for p in bible_obj.get("parts", [])]
    user = f"""You are the director of scene {i + 1}/{n} of a 3D explainer about "{topic}". The scene lasts {dur:.1f} s. Everything on screen must appear exactly when the narrator says it.
Narration word index (use these numbers in 'at'): {idx}
Visual brief: {show}
Scene focus in the shared 3D world: {json.dumps(bible_obj.get('scenes', [{}] * n)[i] if i < len(bible_obj.get('scenes', [])) else {}, ensure_ascii=False)}
Parts that exist: {parts}
Figures to show if natural: {json.dumps(numbers, ensure_ascii=False)}

Return JSON (times are word indexes or a Bangla substring of a word; never invent a time):
{{"camera": [{{"at": 0, "look": "anchor_name", "dist": 4.5, "az": 25, "el": 20, "fov": 35, "e": "inOut"}}, ...],
 "tracks": {{"explode": [{{"at": 0, "v": 0}}, {{"at": 6, "v": 1}}]}},
 "callouts": [{{"anchor": "anchor_name", "title": "Bangla label, max 4 words", "sub": "Bangla one short line (optional)", "n": 1, "from": 7, "to": 11, "side": "right"}}],
 "counters": [{{"value": 494513, "count": true, "label": "Bangla unit", "from": 3, "to": 8, "y": 0.18}}  or  {{"text": "২০২৭", "label": "...", "from": 2, "to": 6}}],
 "anchors": ["every_anchor_name_you_use"]}}
Rules:
- camera: 3-5 keys. The camera orbits around the anchor named in 'look' (az = degrees around it, el = elevation, dist = distance in scene units; the whole object is about 2 units wide). For a micro zoom move dist from ~4 down to 0.3-0.9 on a small part; to pull back, go up again. Start wide, end on the idea of the scene. A key at the word where the narration changes topic.
- tracks: 1-3 named progress curves (0..1) the artist will animate: e.g. explode (parts separate), flow (particles visible/speed), glow, open, power. Names are snake_case English. Start each at 0 at a word BEFORE its moment and reach 1 on the word that triggers it ('সরালেই' -> explode reaches 1 there).
- callouts: 1-3, each pins a Bangla label (title <= 4 words, clear and exact) with a thin leader line to a named anchor, shown while that word is spoken ('from' = first word, 'to' = last word). 'n' numbers them 1,2,3 when they form a sequence.
- BENCHMARK LOOK: in an 'exploded' shot name 2-3 layers with callouts (1,2,3) so each layer is labelled while it is spoken; in an 'overview' shot a callout may mark the real size; in a 'micro' shot the camera must end at dist 0.3-0.9 on a small part (a deep zoom, not a slight push-in) with one callout naming what it is and a 'sub' with the exact figure. Never leave a scene with zero callouts unless it only shows a big counter.
- counters: a big number or year only when the narration says it; value is a plain number; 'count': true makes it count up.
- anchors: snake_case English names (a-z, 0-9, _), max 6 in total, each is a real part of the object that the artist will mark. Use the part names above where possible.
- Bangla text must be correct, natural and short."""
    return SYS_JSON, user


def scene_code(topic: str, i: int, n: int, narration: str, show: str, bible_obj: dict, d: dict, dur: float, fix: str = "", prev: str = "") -> tuple[str, str]:
    callouts = {c["anchor"]: f'{c["title"]} {c.get("sub") or ""}'.strip() for c in d["callouts"]}
    anchors = [{"name": a, "meaning": callouts.get(a, "camera focus / part of the object")} for a in d["requiredAnchors"]]
    cams = [f'{k["t"]:.1f}s look at {k["look"]} dist {k["dist"]}' for k in d["camera"]]
    trk = [{"name": k, "curve": [f'{x["t"]:.1f}s -> {x["v"]}' for x in v]} for k, v in d["tracks"].items()]
    compact_bible = {"subject": bible_obj.get("subject"), "palette": bible_obj.get("style", {}).get("palette"), "parts": bible_obj.get("parts"),
                     "this_scene": (bible_obj.get("scenes") or [{}] * n)[i] if i < len(bible_obj.get("scenes", [])) else {}}
    fixblock = ""
    if fix:
        fixblock = (f"\n\nYOUR PREVIOUS CODE FAILED. Fix every error below, keep everything that works, and return the COMPLETE corrected code.\n"
                    f"ERRORS:\n{fix}\nPREVIOUS CODE:\n```js\n{prev[:9000]}\n```")
    user = f"""Write the 3D scene {i + 1}/{n} of an explainer about "{topic}" ({dur:.1f} s).
Narration (Bangla, for meaning): {narration}
What must be seen: {show}
Shared world (keep parts, colours and layer order identical across scenes): {json.dumps(compact_bible, ensure_ascii=False)}
The ctx.palette keys: bg, accent, accent2, ink (use them).

THE DIRECTOR ALREADY DECIDED (your code must satisfy this exactly):
- Anchors you MUST register with ctx.anchor(name, ...) (place each on the real part it means): {json.dumps(anchors, ensure_ascii=False)}
- Tracks you MUST read with ctx.T(name) in update and use to animate (0 -> 1 curves): {json.dumps(trk)}
- Camera plan (so put real detail where it will zoom): {cams}

{RULES}

{API_DOC}

Complete working example of the format (different subject):
{EXAMPLE}
{fixblock}"""
    return SYS_CODE, user
