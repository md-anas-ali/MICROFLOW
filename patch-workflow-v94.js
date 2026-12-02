#!/usr/bin/env node
const fs = require("fs");
const SRC = process.argv[2] || "My_workflow_v93_Universal_Studio.json";
const DST = "My_workflow_v94_Universal_Studio.json";
if (!fs.existsSync(SRC)) { console.error("[patch] source not found: " + SRC); process.exit(1); }
const wf = JSON.parse(fs.readFileSync(SRC, "utf8"));
const nodes = wf.nodes || [];
if (nodes.length !== 80) { console.error("[patch] expected 80 nodes, found " + nodes.length); process.exit(1); }
const find = (n) => { const x = nodes.find((y) => y.name === n); if (!x) throw new Error("node not found: " + n); return x; };

const tts = find("TTS (Edge->Silent)");
tts.parameters = tts.parameters || {};
tts.parameters.binary = "python3";
tts.parameters.args = ["-c", `import os, sys, json, subprocess, urllib.request, urllib.parse
TEXT = """{{ $json.text }}"""
VOICE = """{{ $json.voice || 'bn-BD-PradeepNeural' }}"""
EMOTION = """{{ $json.emotion || 'neutral' }}"""
OUT = """{{ $json.audio_path || '/tmp/tts.mp3' }}"""
WORDS_OUT = """{{ $json.words_path || '/tmp/tts_words.json' }}"""
EL_KEY = os.environ.get("ELEVENLABS_API_KEY", "").strip()
EL_VOICE = os.environ.get("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")
def eleven():
    if not EL_KEY: return None
    url = "https://api.elevenlabs.io/v1/text-to-speech/" + urllib.parse.quote(EL_VOICE)
    stability = 0.35 if EMOTION == "neutral" else 0.2
    body = json.dumps({"text": TEXT, "model_id": "eleven_v3", "language_code": "bn", "voice_settings": {"stability": stability, "similarity_boost": 0.8}}).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers={"xi-api-key": EL_KEY, "Content-Type": "application/json", "Accept": "audio/mpeg"})
    try:
        with urllib.request.urlopen(req, timeout=90) as r: data = r.read()
        open(OUT, "wb").write(data)
        return {"provider": "eleven_v3", "bytes": len(data)}
    except Exception as e:
        print("ELEVEN_FAILED_" + str(e)[:80].replace(" ", "_")); return None
def edge():
    try:
        subprocess.run(["edge-tts", "--voice", VOICE, "--text", TEXT, "--write-media", OUT, "--write-subtitles", WORDS_OUT], check=True, capture_output=True, text=True, timeout=120)
        return {"provider": "edge_tts", "voice": VOICE}
    except Exception as e:
        print("EDGE_FAILED_" + str(e)[:80].replace(" ", "_")); return None
res = eleven() or edge()
if not res: print("TTS_ALL_PROVIDERS_FAILED"); sys.exit(1)
words = []
try:
    raw = open(WORDS_OUT, encoding="utf-8").read()
    if raw.lstrip().startswith("["): words = json.loads(raw)
    else:
        for line in raw.splitlines():
            if "-->" not in line: continue
            a, b = line.split("-->")
            def sec(s):
                h, m, r = s.strip().replace(",", ".").split(":")
                return int(h) * 3600 + int(m) * 60 + float(r)
            words.append({"word": "", "start": sec(a), "end": sec(b)})
except Exception: pass
json.dump({"provider": res["provider"], "words": words}, open(WORDS_OUT.replace(".json", "_meta.json"), "w"), ensure_ascii=False)
print("TTS_OK_" + res["provider"])`];

const mc = find("Model Controller");
let code = mc.parameters?.jsCode || "";
code = code.replace(/প্রথমত[^\n]*\n/g, "").replace(/দ্বিতীয়ত[^\n]*\n/g, "").replace(/তৃতীয়ত[^\n]*\n/g, "").replace(/firstly[^\n]*\n/gi, "").replace(/secondly[^\n]*\n/gi, "");
mc.parameters = mc.parameters || {};
mc.parameters.jsCode = code + "\nconst __v94Engines = [\"style\",\"aspect_ratio\",\"characters\",\"dialogue_bubbles\",\"environment\",\"camera\",\"physics_vfx\",\"typography\",\"edu_graphics\",\"composition\",\"audio_sync\",\"pacing\"];\nif (out && typeof out === \"object\") { out.director = out.director || {}; out.director.engines = __v94Engines; out.director.aspect_ratio = out.director.aspect_ratio || ($env.MICROFLOW_ASPECT || \"9:16\"); out.director.style = out.director.style || ($env.MICROFLOW_STYLE || \"2d_story\"); }\nreturn out;\n";

const render = find("Render 2D Scene");
render.parameters = render.parameters || {};
render.parameters.binary = "python3";
render.parameters.args = ["-c", `import os, sys, json, subprocess
IDX = {{ $node["Prep Scene"].json.idx }}
PAYLOAD = "/tmp/scene_" + str(IDX) + "_payload.json"
AUDIO = "/tmp/scene_" + str(IDX) + "_trim.mp3"
OUT = "/tmp/scene_" + str(IDX) + "_anim.mp4"
COMP = "Scene-9x16"
try:
    asp = json.load(open(PAYLOAD)).get("aspectRatio", "9:16")
    COMP = {"9:16": "Scene-9x16", "16:9": "Scene-16x9", "1:1": "Scene-1x1"}.get(asp, "Scene-9x16")
except Exception: pass
gh_ok = False
try:
    r = subprocess.run(["gh-render", "--payload", PAYLOAD, "--audio", AUDIO, "--out", OUT, "--composition", COMP, "--timeout", "1800"], capture_output=True, text=True, timeout=1900)
    gh_ok = r.returncode == 0 and os.path.exists(OUT) and os.path.getsize(OUT) > 0
    if not gh_ok: print("GH_RENDER_FAILED_" + (r.stderr or r.stdout)[:200].replace("\\n", " "))
except Exception as e:
    print("GH_RENDER_EXCEPTION_" + str(e)[:160].replace(" ", "_"))
if not gh_ok:
    print("FALLBACK_TO_PILLOW_VECTOR_ENGINE")
    sys.exit(1)
print("RENDER_OK_GH_ACTIONS_" + str(IDX))`];

const makeClip = find("Make Clip");
if (makeClip.parameters && makeClip.parameters.args && makeClip.parameters.args[1]) {
  makeClip.parameters.args[1] = "echo \"remotion_captions=1\" > /tmp/burn_lines.txt\n" + makeClip.parameters.args[1].replace(/ffmpeg -y/g, "ffmpeg -y -hide_banner -loglevel error");
}
wf.name = "My workflow + Social (Bangla 2D Storytelling) - v94 Universal Studio (Remotion on GitHub Actions + Pillow Fallback)";
for (const n of nodes) { const s = JSON.stringify(n.parameters || {}); if (s.length > 78000) { console.error("[patch] node too big: " + n.name + " (" + s.length + ")"); process.exit(1); } }
fs.writeFileSync(DST, JSON.stringify(wf, null, 2));
console.log("[patch] Wrote " + DST + " - " + nodes.length + " nodes preserved");
