#!/usr/bin/env python3
"""Build the v94 n8n workflow from the v93 export + the sources in this repo (reproducible, idempotent).

    python3 scripts/build_workflow.py --base My_workflow_v93_Universal_Studio.json --out My_workflow_v94_Universal_Studio.json

Only five nodes change; every node id, name, position, credential and all connections stay byte-identical:
  Model Controller   prompt: studio direction for the 10 engines + scene-flow rule (no forced enumerators, scene 6 continues the story)
  Parse JSON         passes the studio fields (stable character ids, dialogue, environment, camera extras, physics, typography,
                     edu graphics, composition, audio sync, pacing) through into vector_scene
  TTS (Edge->Silent) offloaded to GitHub Actions through gh-render (scripts/tts/tts_engine.py), local run as fallback
  Render 2D Scene    node-first studio render on GitHub (worker pre-step), QA report fetched back; clean Pillow engine stays the fallback
  Make Clip          uses the studio-mastered audio of the Remotion clip when present (embedded Make Clip source patched)
"""
import argparse, base64, copy, json, lzma, os, re, sys, zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHANGED = ["Model Controller", "Parse JSON", "TTS (Edge->Silent)", "Render 2D Scene", "Make Clip"]
ARGS_LIMIT = 80 * 1024


def node(wf, name):
    for n in wf["nodes"]:
        if n["name"] == name:
            return n
    raise SystemExit("node not found: " + name)


def must_replace(text, old, new, label):
    if text.count(old) != 1:
        raise SystemExit("patch '%s': anchor found %d times (expected 1)" % (label, text.count(old)))
    return text.replace(old, new)


# ------------------------------------------------------------------------------------------------------ Model Controller
STUDIO_PROMPT = (
    "STUDIO DIRECTION (10 engines; add only what the story needs, every key is optional and every value is valid one-line JSON): "
    "style = 2d_story, cartoon, explainer, documentary, whiteboard, infographic, map or motion_graphics; "
    "characters = 1 to 6 people, each {id (a short English word that stays IDENTICAL for the same person in every scene and is never reused for another person), "
    "name, role (hero, friend, elder, female, child), gender (male or female), outfit (panjabi, saree, shirt, jacket, jersey, uniform), x (0.05-0.95), y (0.6-0.9), "
    "scale (0.8-1.2), height (metres, 0.9-1.9), facing (1 or -1), expression (neutral, happy, worried, surprised, sad, angry, thinking, scared), speaking (true or false), "
    "action (idle, walk, run, sit, point, wave, talk, cheer), gesture (open, point, fist, wave, thumbs_up, count, pinch), gazeTarget (a character id or camera), walkTo [x,y] or omit}; "
    "characters never stand on top of each other (keep their x at least 0.25 apart); "
    "dialogue_bubbles = up to 6 items {speaker (a character id), text (a short Bangla line copied from a quoted line of that scene voice), side (left, right, up, down), at (seconds), tone (say, shout, whisper, think)}; "
    "environment = {set (village, dhaka, city, room, road, highway, bridge, forest, mountain, railway, airport, historic, ocean, space, abstract, lab, field), "
    "timeOfDay (dawn, day, dusk, night), weather (none, fog, rain, snow, fire, sparks, ocean_waves, storm), crowd (0-60), traffic (0-12), season, landmark}; "
    "camera may also carry lut (neutral, warm, cool, teal_orange, noir, sad, joy, tension, dream), focusSubject (a character id), dofBlur (0-8), parallax (0-1), trail (0-6), "
    "vignette (0-0.6), shake (0-1), anamorphic (0-1) and cuts [{at, framing (extreme_wide, wide, medium, close_up, extreme_close_up)}] but never film grain; "
    "physics_vfx = {gravity, bodies [{id, shape (box or circle), x, y, w, h, color, spawnAt}], particles [{kind (smoke, sand, soil, dust, debris, snow, sparks), x, y, rate, spread}], "
    "water {level, amplitude, color}, fire {x, y, size}, lightning {x, at}, explosion {x, y, at, size}, fracture {x, y, w, h, at, color}} used only when the line is about a collision, flood, fire, storm or explosion; "
    "typography = {titleStyle (plain, extrude, shape, path, variable, letters, logo), pins [{text, x, y}], keywords [Bangla words to highlight]}; "
    "edu_graphics = {kind (diagram, anatomy, mechanism, timeline, map, chart, metaphor), diagram (atom, cell, water_cycle, solar_system, circuit, dna), "
    "anatomy (heart, lungs, brain, skeleton, eye, digestive), mechanism (gears, piston, pulley, lever, turbine), timeline [{year, label}], "
    "chart {type (bar, line, pie), labels, values}, metaphor (one English keyword)}; "
    "composition = {layout (single, split_h, split_v, pip, parallel), trim {auto: true}}; "
    "audio_sync = {reverb (none, indoor_room, outdoor_street, bridge_echo), sfxCues [{at, prompt (3-6 English words), on (collision, step, splash, whoosh, thunder, explosion)}], panByCharacter (true or false)}; "
    "pacing = {rhythm (slow, steady, fast, building), revealAt (seconds), holdBeforeReveal (seconds)}; "
    "emotion = calm, excited, sad, angry, tense or joy; "
    "map_route = {region (world or bangladesh), from [lon,lat], to [lon,lat], vehicle (bus, plane, train or car)} or omit; "
    "phone_ui = short Bangla text for a phone mockup or empty; weather_fx = none, fog, rain, snow, fire, sparks or ocean_waves. "
    "SCENE FLOW RULE: every scene voice continues the story naturally; never open a scene with an enumerator (the English words first, second, third or the Bangla words for firstly and secondly), "
    "and scene 6 (when the video has one) continues the story beat of scene 5 instead of starting a list."
)
EXTRAS_START = "OPTIONAL SCENE EXTRAS (add only when the story needs them, otherwise omit): "
EXTRAS_END = "style = 2d_story, cartoon, explainer, documentary, whiteboard, infographic, map or motion_graphics."


def patch_model_controller(js):
    a = js.index(EXTRAS_START)
    b = js.index(EXTRAS_END, a) + len(EXTRAS_END)
    new = js[:a] + STUDIO_PROMPT + js[b:]
    for bad in ("`", "${", "\\"):
        if bad in STUDIO_PROMPT:
            raise SystemExit("studio prompt contains %r which would break the template literal" % bad)
    return new


# ------------------------------------------------------------------------------------------------------ Parse JSON
EXTRAS_JS = r"""const _extrasOut = (x) => {
      const o = {};
      if (!x || typeof x !== 'object') return o;
      const ROLES = ['hero','friend','elder','female','child'], OUT = ['panjabi','saree','shirt','jacket','jersey','uniform'],
        EXP = ['neutral','happy','worried','surprised','sad','angry','thinking','scared'], SIDES = ['left','right','up','down'],
        ACT = ['idle','walk','run','sit','point','wave','talk','cheer'], GES = ['open','point','fist','wave','thumbs_up','count','pinch'],
        EMO = ['calm','excited','sad','angry','tense','joy'];
      const num = (v, d, lo, hi) => { const n = Number(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };
      const clone = (v, max) => { try { const t = JSON.stringify(v); if (!t || t.length > max) return undefined; return JSON.parse(t); } catch (e) { return undefined; } };
      const ids = [];
      if (Array.isArray(x.characters)) {
        o.characters = x.characters.slice(0, 6).filter((c) => c && typeof c === 'object').map((c, i) => {
          let id = String(c.character_id || c.id || '').replace(/[^a-zA-Z0-9_]/g, '').slice(0, 20) || ('c' + i);   // stable id: the same person keeps the same face in every scene
          if (ids.includes(id)) id = id + '_' + i;
          ids.push(id);
          const r = { id, role: ROLES.includes(c.role) ? c.role : 'hero', outfit: OUT.includes(c.outfit) ? c.outfit : 'shirt',
            x: num(c.x, 0.5, 0.05, 0.95), y: num(c.y, 0.85, 0.6, 0.95), scale: num(c.scale, 1, 0.5, 1.6), facing: Number(c.facing) === -1 ? -1 : 1,
            expression: EXP.includes(c.expression) ? c.expression : 'neutral', speaking: c.speaking === true, walking: c.walking === true };
          if (ACT.includes(c.action)) r.action = c.action;
          if (GES.includes(c.gesture)) r.gesture = c.gesture;
          if (c.height != null) r.height = num(c.height, 1.7, 0.6, 2.2);
          if (typeof c.gazeTarget === 'string') r.gazeTarget = c.gazeTarget.slice(0, 24);
          if (Array.isArray(c.walkTo) && c.walkTo.length === 2) r.walkTo = [num(c.walkTo[0], 0.5, 0, 1), num(c.walkTo[1], 0.82, 0.6, 0.95)];
          if (c.gender === 'male' || c.gender === 'female') r.gender = c.gender;
          if (typeof c.name === 'string' && c.name.trim()) r.name = c.name.trim().slice(0, 24);
          return r;
        });
      }
      if (Array.isArray(x.dialogue_bubbles)) {
        o.dialogue_bubbles = x.dialogue_bubbles.slice(0, 6).filter((b) => b && typeof b === 'object' && typeof b.text === 'string' && b.text.trim()).map((b) => {
          const sp = String(b.speaker || '');
          const speaker = ids.includes(sp) ? sp : (ids.find((k) => k.toLowerCase() === sp.toLowerCase()) || ids[0] || '');
          const r = { text: String(b.text).slice(0, 80), speaker, side: SIDES.includes(b.side) ? b.side : 'up' };
          if (b.at != null && Number.isFinite(Number(b.at))) r.at = num(b.at, 0, 0, 60);
          if (b.until != null && Number.isFinite(Number(b.until))) r.until = num(b.until, 0, 0, 60);
          if (['say','shout','whisper','think'].includes(b.tone)) r.tone = b.tone;
          return r;
        }).filter((b) => b.speaker);
      }
      if (x.map_route && typeof x.map_route === 'object') {
        const r = x.map_route, ok = (p) => Array.isArray(p) && p.length === 2 && p.every((n) => Number.isFinite(Number(n)));
        if (ok(r.from) && ok(r.to)) o.map_route = { region: r.region === 'bangladesh' ? 'bangladesh' : 'world', from: r.from.map(Number), to: r.to.map(Number), vehicle: ['bus','plane','train','car'].includes(r.vehicle) ? r.vehicle : 'car' };
      }
      if (typeof x.phone_ui === 'string' && x.phone_ui.trim()) o.phone_ui = x.phone_ui.slice(0, 60);
      if (['none','fog','rain','snow','fire','sparks','ocean_waves'].includes(x.weather_fx)) o.weather_fx = x.weather_fx;
      if (['2d_story','cartoon','explainer','documentary','whiteboard','infographic','map','motion_graphics'].includes(x.style)) o.style = x.style;
      // studio engines: validated again by the ProductionDirector on the render runner, here only size-limited JSON passthrough
      [['environment', ['environment','env'], 3000], ['physics_vfx', ['physics_vfx','physics'], 7000], ['typography', ['typography'], 3000], ['edu_graphics', ['edu_graphics','edu'], 4000],
       ['composition', ['composition'], 5000], ['audio_sync', ['audio_sync','audioSync'], 3000], ['pacing', ['pacing'], 2000]].forEach((k) => {
        const src = k[1].find((a) => x[a] && typeof x[a] === 'object' && !Array.isArray(x[a]));
        const v = src ? clone(x[src], k[2]) : undefined;
        if (v && typeof v === 'object') o[k[0]] = v;
      });
      if (x.camera && typeof x.camera === 'object') {
        const cs = clone(x.camera, 3000);
        if (cs && typeof cs === 'object') { ['move','type','motion','amount','z0','z1','x0','x1','y0','y1'].forEach((k) => { delete cs[k]; }); delete cs.grain; if (Object.keys(cs).length) o.camera_studio = cs; }
      }
      if (EMO.includes(String(x.emotion || '').toLowerCase())) o.emotion = String(x.emotion).toLowerCase();
      return o;
    };
"""


def patch_parse_json(js):
    a = js.index("const _extrasOut = (x) => {")
    b = js.index("const _xtra = _extrasOut(vs);", a)
    return js[:a] + EXTRAS_JS + "    " + js[b:]


# ------------------------------------------------------------------------------------------------------ embedded Python blobs
BLOB_RE = re.compile(r"(\w+) = __import__\('(lzma|zlib)'\)\.decompress\(__import__\('base64'\)\.b64decode\('([A-Za-z0-9+/=]+)'\)\)")


def blob_decode(mod, b64):
    raw = base64.b64decode(b64)
    return (lzma.decompress(raw) if mod == "lzma" else zlib.decompress(raw)).decode("utf-8")


def blob_encode(src):
    return base64.b64encode(lzma.compress(src.encode("utf-8"), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=9 | lzma.PRESET_EXTREME)).decode("ascii")


def patch_blob(script, var, fn):
    found = [m for m in BLOB_RE.finditer(script) if m.group(1) == var]
    if len(found) != 1:
        raise SystemExit("blob %s found %d times" % (var, len(found)))
    m = found[0]
    new_src = fn(blob_decode(m.group(2), m.group(3)))
    rep = "%s = __import__('lzma').decompress(__import__('base64').b64decode('%s'))" % (var, blob_encode(new_src))
    return script[:m.start()] + rep + script[m.end():]


MASTER_OLD = """        cmd_a = ['ffmpeg', '-y', '-threads', '0', '-i', _ANIM, '-i', AUD_OUT, '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-af', 'apad',
                 '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '1', '-t', '%.3f' % CDUR, CLIP]"""
MASTER_NEW = """        cmd_a = ['ffmpeg', '-y', '-threads', '0', '-i', _ANIM, '-i', AUD_OUT, '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-af', 'apad',
                 '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '1', '-t', '%.3f' % CDUR, CLIP]
        # v94: the studio render already carries the MASTERED audio (voice chain, reverb, SFX, -14 LUFS): use it instead of voice + the simple SFX mix (mono like the rest of the pipeline)
        if ANIM_META.get('audio_mastered') and media_ok(_ANIM, 'a:0'):
            cmd_a = ['ffmpeg', '-y', '-threads', '0', '-i', _ANIM, '-map', '0:v:0', '-map', '0:a:0', '-c:v', 'copy', '-af', 'apad',
                     '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-ac', '1', '-t', '%.3f' % CDUR, CLIP]
            print('ANIMATED_CLIP_%d_STUDIO_MASTERED_AUDIO' % IDX)"""


def patch_make_src(src):
    return must_replace(src, MASTER_OLD, MASTER_NEW, "make_clip mastered audio")


QA_OUT_OLD = "_outs = ['/tmp/scene_%d_anim.*' % IDX, CLIP, '/tmp/srt_lines.txt', '/tmp/card_lines.txt', '/tmp/burn_lines.txt']"
QA_OUT_NEW = "_outs = ['/tmp/scene_%d_anim.*' % IDX, CLIP, '/tmp/scene_%d_qa.json' % IDX, '/tmp/srt_lines.txt', '/tmp/card_lines.txt', '/tmp/burn_lines.txt']"
QA_PRINT_OLD = "        print('GH_RENDER_MUX_OK scene %d (anim + clip produced in one GitHub job)' % IDX, flush=True)"
QA_PRINT_NEW = """        try:
            _qa = json.load(open('/tmp/scene_%d_qa.json' % IDX))
            print('STUDIO_QA scene %d ok=%s warn=%s err=%s aspect=%s mode=%s quality=%s' % (IDX, _qa.get('ok'), _qa.get('counts', {}).get('warn'), _qa.get('counts', {}).get('error'), _qa.get('aspect'), _qa.get('mode'), (_qa.get('quality') or {}).get('reason', [''])[0]), flush=True)
        except Exception:
            print('STUDIO_QA scene %d not produced (Pillow vector engine rendered this scene)' % IDX, flush=True)
        print('GH_RENDER_MUX_OK scene %d (anim + clip produced in one GitHub job)' % IDX, flush=True)"""


def patch_render_main(script):
    script = must_replace(script, QA_OUT_OLD, QA_OUT_NEW, "render outputs")
    script = must_replace(script, QA_PRINT_OLD, QA_PRINT_NEW, "render qa print")
    script = patch_blob(script, "MAKE_SRC", patch_make_src)
    return script


def patch_make_main(script):
    return patch_blob(script, "MAKE_SRC", patch_make_src)


# ------------------------------------------------------------------------------------------------------ TTS node
TTS_WRAPPER = r'''import os, sys, json, base64, lzma, subprocess, glob, random
# v94 TTS: the whole voice stage (ElevenLabs eleven_v3 bn primary, Edge bn-BD backup, multi-character dialogue, emotion modulation,
# word timestamps, ElevenLabs SFX) is scripts/tts/tts_engine.py. It runs on a GitHub Actions runner through gh-render; if that is not
# possible or fails, the very same file runs here (Render keeps python + edge-tts exactly as before; nothing new is installed).
GH_BIN = os.environ.get('MICROFLOW_GH_RENDER_PATH', '/usr/local/bin/gh-render')
GH_ON = bool(os.environ.get('GITHUB_TOKEN', '').strip()) and bool(os.environ.get('GITHUB_REPO', '').strip()) and os.environ.get('MICROFLOW_GH_OFFLOAD', '1').strip() != '0' and os.environ.get('MICROFLOW_TTS_GH', '1').strip() != '0'
IDX = {{ $node["Prep Scene"].json.idx }}
CAPTION_TEXT = r"""{{ $node["Prep Scene"].json.voiceSrtSafe }}"""
# the SPOKEN text has every Bengali number written out as words; the on-screen captions keep the digits
TEXT = r"""{{ $node["Prep Scene"].json.voiceTts }}"""
TTS_COUNTS = "{{ $node["Prep Scene"].json.ttsCounts }}".strip()
SFX_PROMPT = r"""{{ $node["Prep Scene"].json.sfx_prompt }}""".strip()
SCENE_EMOTION = "{{ $node["Prep Scene"].json.scene_emotion }}".strip()
VS_B64 = "{{ $node["Prep Scene"].json.vector_scene_b64 }}".strip()
ENGINE_SRC = __import__('lzma').decompress(__import__('base64').b64decode('@@ENGINE_B85@@')).decode('utf-8')

def _vs():
    try:
        return json.loads(base64.b64decode(VS_B64).decode('utf-8')) if VS_B64 else {}
    except Exception:
        return {}
vs = _vs()
chars = [{'id': c.get('id'), 'role': c.get('role'), 'gender': c.get('gender'), 'name': c.get('name')} for c in (vs.get('characters') or []) if isinstance(c, dict)]
cues = []
for c in ((vs.get('audio_sync') or {}).get('sfxCues') or []):
    if isinstance(c, dict) and c.get('prompt'):
        cues.append({'at': c.get('at', 0), 'prompt': str(c.get('prompt'))[:80], 'on': c.get('on', '')})
emotion = str(vs.get('emotion') or SCENE_EMOTION or '').lower()
spec = {'idx': IDX, 'caption': CAPTION_TEXT, 'text': TEXT, 'counts': TTS_COUNTS, 'sfx_prompt': SFX_PROMPT, 'emotion': emotion,
        'characters': chars, 'bubbles': vs.get('dialogue_bubbles') or [], 'sfx_cues': cues}
SPEC = '/tmp/tts_in_%d.json' % IDX
with open(SPEC, 'w', encoding='utf-8') as fh:
    json.dump(spec, fh, ensure_ascii=False)
JOB = 'tts%d-%s' % (IDX, os.urandom(3).hex())
ENG = '/tmp/ghjob/%s/tts_engine.py' % JOB
os.makedirs(os.path.dirname(ENG), exist_ok=True)
with open(ENG, 'w', encoding='utf-8') as fh:
    fh.write(ENGINE_SRC)

OUT = '/tmp/scene_%d.mp3' % IDX
def _ok(p):
    return os.path.exists(p) and os.path.getsize(p) > 0
def _engines():
    try:
        return json.load(open('/tmp/scene_%d_tts.meta.json' % IDX)).get('engines') or []
    except Exception:
        return []
for _f in ('/tmp/scene_%d_dialogue.json' % IDX, '/tmp/scene_%d_tts.meta.json' % IDX):
    try:
        os.remove(_f)
    except OSError:
        pass

def _local():
    print('TTS_LOCAL_ENGINE scene %d' % IDX, flush=True)
    return subprocess.run([sys.executable, '-u', ENG, SPEC]).returncode

if GH_ON:
    ins = [SPEC] + [p for p in ('/tmp/voice_choice.txt', '/tmp/voice_offline_choice.txt', '/tmp/el_off.flag', '/tmp/edge_voices_cache.json', '/tmp/scene_%d_tts.key' % IDX, OUT,
                                '/tmp/scene_%d_words.json' % IDX) if _ok(p)] + glob.glob('/tmp/scene_%d_sfx*.mp3' % IDX)
    outs = [OUT, '/tmp/scene_%d_words.json' % IDX, '/tmp/scene_%d_dialogue.json' % IDX, '/tmp/scene_%d_tts.meta.json' % IDX, '/tmp/scene_%d_tts.key' % IDX,
            '/tmp/scene_%d_sfx*.mp3' % IDX, '/tmp/voice_choice.txt', '/tmp/voice_offline_choice.txt', '/tmp/el_off.flag', '/tmp/edge_voices_cache.json']
    cmd = [GH_BIN, '--job-id', JOB, '--timeout', '600', '--script', ENG]
    for i in ins:
        cmd += ['--input', i]
    for o in outs:
        cmd += ['--output', o]
    print('GH_JOB_START %s (TTS on GitHub Actions)' % JOB, flush=True)
    rc = subprocess.run(cmd).returncode
    if rc == 0 and _ok(OUT):
        print('GH_TTS_OK scene %d engines=%s' % (IDX, ','.join(_engines()) or '?'), flush=True)
        # ElevenLabs configured here but not on GitHub (repo secrets missing) -> upgrade the voice locally once instead of silently downgrading
        if os.environ.get('ELEVENLABS_API_KEY', '').strip() and os.environ.get('ELEVENLABS_VOICE_ID', '').strip() and not any(e.startswith('elevenlabs') for e in _engines()) and not os.path.exists('/tmp/el_off.flag'):
            print('GH_TTS_NO_ELEVENLABS (add repo secrets ELEVENLABS_API_KEY / ELEVENLABS_VOICE_ID to keep this on GitHub) -> local ElevenLabs pass', flush=True)
            _local()
        sys.exit(0 if _ok(OUT) else 1)
    print('GH_TTS_FAILED rc=%s -> local fallback' % rc, flush=True)
else:
    print('GH_OFF tts: GITHUB_TOKEN/GITHUB_REPO not visible -> local', flush=True)
sys.exit(_local())
'''


def make_tts_args(old_args):
    engine = open(os.path.join(ROOT, "scripts", "tts", "tts_engine.py"), encoding="utf-8").read()
    b85 = base64.b64encode(lzma.compress(engine.encode("utf-8"), format=lzma.FORMAT_XZ, check=lzma.CHECK_CRC64, preset=9 | lzma.PRESET_EXTREME)).decode("ascii")
    assert "{{" not in b85 and "}}" not in b85 and "'" not in b85      # n8n evaluates {{ }} inside the args
    script = TTS_WRAPPER.replace("@@ENGINE_B85@@", b85)
    args = list(old_args)
    args[1] = script
    return args


# ------------------------------------------------------------------------------------------------------ verification
def verify(base, new):
    problems = []
    if len(base["nodes"]) != len(new["nodes"]):
        problems.append("node count %d -> %d" % (len(base["nodes"]), len(new["nodes"])))
    bmap = {n["id"]: n for n in base["nodes"]}
    for n in new["nodes"]:
        o = bmap.get(n["id"])
        if not o:
            problems.append("new node id " + n["id"])
            continue
        for k in ("name", "type", "typeVersion", "position", "credentials"):
            if o.get(k) != n.get(k):
                problems.append("%s: %s changed" % (n["name"], k))
        if n["name"] not in CHANGED and o != n:
            problems.append("%s changed but is not on the change list" % n["name"])
    if base.get("connections") != new.get("connections"):
        problems.append("connections changed")
    for k in base:
        if k not in ("nodes", "name", "versionId", "meta") and base[k] != new.get(k):
            problems.append("top-level %s changed" % k)
    for name in ("Render 2D Scene", "Make Clip", "TTS (Edge->Silent)"):
        size = sum(len(a.encode("utf-8")) for a in node(new, name)["parameters"]["args"])
        if size >= ARGS_LIMIT:
            problems.append("%s args %d bytes >= 80 KB" % (name, size))
    return problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    base = json.load(open(a.base, encoding="utf-8"))
    wf = copy.deepcopy(base)

    mc = node(wf, "Model Controller")["parameters"]
    mc["jsCode"] = patch_model_controller(mc["jsCode"])
    pj = node(wf, "Parse JSON")["parameters"]
    pj["jsCode"] = patch_parse_json(pj["jsCode"])
    tts = node(wf, "TTS (Edge->Silent)")["parameters"]
    tts["args"] = make_tts_args(tts["args"])
    r2 = node(wf, "Render 2D Scene")["parameters"]
    r2["args"][1] = patch_render_main(r2["args"][1])
    mk = node(wf, "Make Clip")["parameters"]
    mk["args"][1] = patch_make_main(mk["args"][1])
    if isinstance(wf.get("name"), str):
        wf["name"] = wf["name"].replace("v93", "v94").replace("v92", "v94")

    problems = verify(base, wf)
    if problems:
        print("VERIFY FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
        return 1
    with open(a.out, "w", encoding="utf-8") as fh:
        json.dump(wf, fh, ensure_ascii=False, indent=2)
    sizes = {n: sum(len(x.encode("utf-8")) for x in node(wf, n)["parameters"]["args"]) for n in ("Render 2D Scene", "Make Clip", "TTS (Edge->Silent)")}
    print("OK %s: %d nodes, changed %s, args bytes %s" % (a.out, len(wf["nodes"]), CHANGED, sizes))
    return 0


if __name__ == "__main__":
    sys.exit(main())
