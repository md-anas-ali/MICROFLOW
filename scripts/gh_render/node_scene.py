#!/usr/bin/env python3
"""Node-first scene render, run INSIDE the GitHub Actions job before render_scene.py.

Reads /tmp/scene_N_payload.json (written by Reset Scene Image and uploaded by gh-render), builds a
video_engine ScenePayload (characters, bubbles, environment, map, phone, camera, voice-driven
lip-sync envelope), runs `node video_engine/render_cli.mjs`, and on success writes the
animation + metadata that make_clip.py expects and drops a marker so the Pillow engine is skipped.

Always exits 0: any failure just leaves the marker absent, and the Pillow vector engine
(render_scene.py) runs as the automatic fallback.
"""
import base64, glob, json, os, re, shutil, subprocess, sys, array

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CLI = "/workspace/video_engine/render_cli.mjs" if os.path.exists("/workspace/video_engine/render_cli.mjs") else os.path.join(ROOT, "video_engine", "render_cli.mjs")
MARK = "/tmp/node_render_ok"
ASPECTS = ("9:16", "16:9", "1:1")
ENV_MAP = {"space": "space", "ocean": "ocean", "underwater": "ocean", "village": "village", "field": "village",
           "city": "city", "road": "city", "office": "room", "home": "room", "lab": "room"}
ROLES = ("hero", "friend", "elder", "female", "child")
OUTFITS = ("panjabi", "saree", "shirt", "jacket", "jersey", "uniform")
EXPR = ("neutral", "happy", "worried", "surprised", "sad", "angry", "thinking", "scared")
ENGINE_KEYS = ("camera", "physics", "typography", "edu", "composition", "audioSync", "pacing", "groups", "dialogue", "words", "emotion", "topic")
ALIASES = {"environment": "env", "physics_vfx": "physics", "edu_graphics": "edu", "audio_sync": "audioSync"}
SIDES = ("left", "right", "up", "down")
WEATHER = ("none", "fog", "rain", "snow", "fire", "sparks", "ocean_waves")
FPS = 30


def say(msg):
    print("NODE_SCENE " + msg, flush=True)


def probe_duration(path):
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return float(r.stdout.strip())


def voice_envelope(path, frames):
    """Per-frame RMS loudness (0..1) of the voice, from 8 kHz mono PCM, one sample per video frame."""
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"],
                       capture_output=True)
    pcm = array.array("h")
    pcm.frombytes(r.stdout[: len(r.stdout) - (len(r.stdout) % 2)])
    per = 8000 // FPS
    out = []
    for f in range(frames):
        seg = pcm[f * per:(f + 1) * per]
        if not seg:
            out.append(0.0)
            continue
        out.append((sum(x * x for x in seg) / len(seg)) ** 0.5 / 32768.0)
    peak = max(out) or 1.0
    return [round(min(1.0, v / peak), 3) for v in out]


KEEP_HEAD, KEEP_TAIL, SIL_DB = 0.04, 0.10, -48     # identical to Make Clip's trim_voice so both engines cut the voice the same way


def trim_voice(path, idx):
    """Cut digital silence from head/tail (never inside a word) -> (file, head_offset_seconds). Writes /tmp/scene_N_trim.mp3."""
    try:
        full = probe_duration(path)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "silencedetect=noise=%ddB:d=0.10" % SIL_DB, "-f", "null", "-"],
                           capture_output=True, text=True, timeout=60)
        starts = [float(x) for x in re.findall(r"silence_start: (-?[0-9.]+)", r.stderr)]
        ends = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", r.stderr)]
        lo, hi = 0.0, full
        if starts and starts[0] <= 0.05 and ends:
            lo = ends[0]
        if starts and (len(starts) > len(ends) or ends[-1] >= full - 0.12):
            hi = starts[-1]
        wl = load_json("/tmp/scene_%d_words.json" % idx, [])
        if wl:
            lo = min(lo, float(wl[0][0]))
            hi = max(hi, float(wl[-1][1]))
        if hi - lo < 0.8:
            return path, 0.0
        t0, t1 = max(0.0, lo - KEEP_HEAD), min(full, hi + KEEP_TAIL)
        out = "/tmp/scene_%d_trim.mp3" % idx
        dur = t1 - t0
        fade = "afade=t=in:st=0:d=0.01,afade=t=out:st=%.3f:d=0.03" % max(0.0, dur - 0.03)
        rr = subprocess.run(["ffmpeg", "-y", "-ss", "%.3f" % t0, "-t", "%.3f" % dur, "-i", path, "-af", fade, "-c:a", "libmp3lame", "-b:a", "192k", out],
                            capture_output=True, text=True, timeout=60)
        if rr.returncode == 0 and os.path.exists(out) and os.path.getsize(out) > 0 and probe_duration(out) >= 0.8:
            return out, t0
    except Exception:
        pass
    return path, 0.0


def load_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return default


def image_has_content(path):
    """v102: True only for a real illustration. A missing / black placeholder / flat colour / smooth gradient picture
    (what a failed image provider returns) must NOT become the scene backdrop - it showed up as an empty blue screen."""
    try:
        if not (os.path.exists(path) and os.path.getsize(path) > 3000):
            return False
        w, h = 108, 192
        r = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-vf", "scale=%d:%d:flags=area,format=gray" % (w, h), "-frames:v", "1", "-f", "rawvideo", "-"],
                           capture_output=True, timeout=30)
        g = r.stdout
        if len(g) != w * h:
            return True                     # cannot judge -> keep the old behaviour (fail open)
        mean = sum(g) / float(len(g))
        std = (sum((v - mean) ** 2 for v in g) / float(len(g))) ** 0.5
        if mean <= 18 or std < 4:
            return False
        hit = sum(1 for i in range(len(g) - w - 1) if (i % w) != w - 1 and max(abs(g[i + 1] - g[i]), abs(g[i + w] - g[i])) > 20)
        return hit / float(len(g)) >= 0.006
    except Exception:
        return True


def decode_vs(b64):
    try:
        return json.loads(base64.b64decode(b64).decode("utf-8"))
    except Exception:
        return {}


def characters_from(vs):
    out = []
    for i, c in enumerate((vs.get("characters") or [])[:6]):
        if not isinstance(c, dict):
            continue
        out.append({
            "id": str(c.get("id") or "c%d" % i), "role": c.get("role") if c.get("role") in ROLES else "hero",
            "outfit": c.get("outfit") if c.get("outfit") in OUTFITS else "shirt",
            "x": min(0.95, max(0.05, float(c.get("x", 0.5)))), "y": min(0.95, max(0.6, float(c.get("y", 0.85)))),
            "scale": min(1.2, max(0.8, float(c.get("scale", 1)))), "facing": -1 if c.get("facing") == -1 else 1,
            "expression": c.get("expression") if c.get("expression") in EXPR else "neutral",
            "speaking": c.get("speaking") is True, "walking": c.get("walking") is True,
        })
        for k in ("action", "gesture", "gazeTarget", "walkTo", "group", "gender", "height", "name"):
            if c.get(k) is not None:
                out[-1][k] = c[k]
    return out


# ---- v103: meaning-aware visuals -------------------------------------------------------------------------------
# The scene text/title decides WHAT is shown (phone, brain, hourglass, warning, target ...), HOW the narrator looks
# (worried / happy / surprised) and the MOOD of the place (dusk for problems, dawn for solutions). Without this every scene of an
# abstract topic (dopamine, habits, money ...) was the same character in front of an empty blue wall.
PHONE_RE = re.compile(r"নোটিফিকেশন|ফোন|মোবাইল|স্ক্রিন|স্ক্রল|সোশ্যাল|মিডিয়া|ডিজিটাল|রিল|ইউটিউব|ফেসবুক|ইন্সটাগ্রাম|অ্যাপ|ইন্টারনেট|গেম|notification|phone|screen|social", re.I)
BRAIN_RE = re.compile(r"মস্তিষ্ক|মগজ|ডোপামিন|স্নায়ু|মনোযোগ|ফোকাস|ঘুম|স্মৃতি|brain|dopamine|focus", re.I)
META_RULES = [
    (re.compile(r"সময়|ঘণ্টা|ঘন্টা|মিনিট|অপচয়|দেরি|বছর|ঘড়ি|time"), "hourglass"),
    (re.compile(r"ভুল|পথ|সংকট|সমস্যা|বিপদ|ঝুঁকি|ক্ষতি|আসক্তি|নেশা|ফাঁদ|সতর্ক|danger|trap"), "warning"),
    (re.compile(r"সমাধান|সংকল্প|লক্ষ্য|সাফল্য|পরিকল্পনা|আজ|শুরু|জয়|goal|solution"), "target"),
    (re.compile(r"টাকা|খরচ|দাম|আয়|অর্থ|ব্যবসা|সঞ্চয়"), "coins"),
    (re.compile(r"স্বাস্থ্য|রোগ|শরীর|ব্যায়াম|খাবার|ভালোবাসা|সুখ|আনন্দ"), "heart"),
    (re.compile(r"শক্তি|বিদ্যুৎ|ব্যাটারি|ক্লান্ত|এনার্জি|energy"), "bolt"),
    (re.compile(r"শেখা|শিক্ষা|জ্ঞান|বই|পড়|পড়া|অভ্যাস"), "book"),
    (re.compile(r"কেন|প্রশ্ন|রহস্য|কীভাবে|কিভাবে"), "question"),
    (re.compile(r"ধারণা|আইডিয়া|চিন্তা|আবিষ্কার|উপায়"), "bulb"),
    (re.compile(r"বৃদ্ধি|বাড়|উন্নতি|বিকাশ"), "plant"),
]
BAD_RE = re.compile(r"ভুল|সমস্যা|ক্ষতি|নষ্ট|অপচয়|আসক্ত|নেশা|ফাঁদ|বিপদ|ঝুঁকি|ক্লান্ত|দুশ্চিন্তা|চাপ|হারি|কষ্ট|ব্যর্থ|বন্যা|অবনতি|সংকট")
GOOD_RE = re.compile(r"সমাধান|সংকল্প|উপায়|সফল|আনন্দ|সুখ|ভালো|শান্ত|উন্নতি|জয়|লক্ষ্য|পরিকল্পনা|সুবিধা|শুরু")
ASK_RE = re.compile(r"কেন|কীভাবে|কিভাবে|জানেন কি|অবাক|আশ্চর্য|রহস্য|\?|\u061f")
CAM_CYCLE = ("zoom_in", "pan_right", "zoom_out", "pan_left")


def feeling_layer(payload, idx):
    """Adds meaning-matched visuals to a scene that has no usable AI picture. Authored (Model Controller) fields always win."""
    try:
        if payload.get("image"):
            return
        text = " ".join([str(payload.get("topic") or ""), " ".join(l.get("text", "") for l in payload.get("lines", [])), str(payload.get("caption") or "")])
        title = (payload.get("lines") or [{}])[0].get("text", "") if payload.get("lines") else ""
        key = title + " " + text
        bad, good, ask = bool(BAD_RE.search(key)), bool(GOOD_RE.search(key)), bool(ASK_RE.search(key))
        mood = "bad" if bad and not good else "good" if good and not bad else "ask" if ask else "calm"
        chars = payload.get("characters") or []
        # 1. what to show
        picked = None
        if not any(payload.get(k) for k in ("edu", "physics", "map", "phoneText")):
            rules = [(PHONE_RE, "phone"), (BRAIN_RE, "brain")] + [(rx, nm) for rx, nm in META_RULES]
            for src in (title, text):                 # the headline decides first, the narration only if the headline says nothing
                for rx, name in rules:
                    if src and rx.search(src):
                        picked = name
                        break
                if picked:
                    break
            if picked == "phone":
                payload["phoneText"] = (title or text.strip().split("।")[0])[:24] or "..."
            elif picked == "brain":
                payload["edu"] = {"kind": "anatomy", "anatomy": "brain", "labels": []}
            elif picked:
                payload["edu"] = {"kind": "metaphor", "metaphor": picked}
        # 2. narrator: expression + out of the way of the graphic
        for c in chars:
            if c.get("expression", "neutral") == "neutral":
                c["expression"] = {"bad": "worried", "good": "happy", "ask": "surprised"}.get(mood, "thinking" if picked else "happy")
        if picked and chars and all(0.35 <= float(c.get("x", 0.5)) <= 0.65 for c in chars):
            for k, c in enumerate(chars):
                c["x"] = 0.27 if picked == "phone" else 0.8
                c["scale"] = 0.85
                c["facing"] = 1 if picked == "phone" else -1
        # 3. place mood
        env = dict(payload.get("env") or {})
        if not env.get("set"):
            env["set"] = "room" if picked == "phone" else "abstract"
        env.setdefault("timeOfDay", "dusk" if mood == "bad" else "dawn" if mood == "good" else "day")
        env.setdefault("weather", "fog" if mood == "bad" and picked in ("warning", "hourglass") else "none")
        payload["env"] = env
        if "emotion" not in payload and mood in ("bad", "good", "ask"):
            payload["emotion"] = {"bad": "tense", "good": "joy", "ask": "excited"}[mood]
        # 4. different camera every scene (no copy-paste feeling)
        if "camera" not in payload:
            payload["camera"] = {"move": CAM_CYCLE[idx % 4], "amount": 0.45 if mood == "bad" else 0.3}
        say("scene %d: meaning visuals -> %s, mood=%s" % (idx, picked or "none", mood))
    except Exception as e:                       # never break the render because of decoration
        say("scene %d: feeling_layer skipped (%s)" % (idx, e))


def build_payload(idx):
    P = json.load(open("/tmp/scene_%d_payload.json" % idx, encoding="utf-8"))
    sv = lambda k: "" if P.get(k) is None else str(P.get(k))
    mp3 = "/tmp/scene_%d.mp3" % idx
    if not os.path.exists(mp3) or os.path.getsize(mp3) == 0:
        raise RuntimeError("voice file missing: " + mp3)
    aud, t0 = trim_voice(mp3, idx)
    dur = min(120.0, max(1.0, probe_duration(aud) + 0.3))
    frames = int(round(dur * FPS))
    vs = decode_vs(sv("vector_scene_b64").strip())
    bg = (vs.get("background") or {}) if isinstance(vs.get("background"), dict) else {}
    top = str(bg.get("top", ""))
    background = top if re.fullmatch(r"#[0-9a-fA-F]{6}", top) else "#101828"
    aspect = P.get("aspect") if P.get("aspect") in ASPECTS else "9:16"
    title = sv("card_title").strip()
    payload = {
        "idx": idx, "durationSec": dur, "aspect": aspect,
        "mode": vs.get("style") if vs.get("style") in ("2d_story", "cartoon", "explainer", "documentary", "whiteboard", "infographic", "map", "motion_graphics") else "2d_story",
        "background": background,
        "image": "/tmp/scene_%d.jpg" % idx if image_has_content("/tmp/scene_%d.jpg" % idx) else None,
        "lines": [{"text": title, "at": 0.2}] if title else [],
        "caption": sv("voiceSrtSafe").strip()[:160], "glow": [], "fontFamily": "Noto Sans Bengali",
        "voiceEnvelope": voice_envelope(aud, frames),
    }
    words = [{"start": max(0.0, float(w[0]) - t0), "end": max(0.0, float(w[1]) - t0), "text": str(w[2])}
             for w in load_json("/tmp/scene_%d_words.json" % idx, []) if isinstance(w, list) and len(w) >= 3]
    if words:
        payload["words"] = words
    dlg = [{"speaker": str(d.get("speaker", "narrator")), "text": str(d.get("text", "")), "start": max(0.0, float(d.get("start", 0)) - t0),
            "end": max(0.0, float(d.get("end", 0)) - t0), "emotion": d.get("emotion"), "gender": d.get("gender")}
           for d in load_json("/tmp/scene_%d_dialogue.json" % idx, []) if isinstance(d, dict)]
    if dlg:
        payload["dialogue"] = dlg
    tmeta = load_json("/tmp/scene_%d_tts.meta.json" % idx, {})
    if tmeta.get("emotion") and "emotion" not in payload and tmeta["emotion"] in ("calm", "excited", "sad", "angry", "tense", "joy"):
        payload["emotion"] = tmeta["emotion"]
    chars = characters_from(vs)
    if chars:
        payload["characters"] = chars
    ids = [c["id"] for c in chars]
    bubbles = []
    for b in (vs.get("dialogue_bubbles") or [])[:6]:
        if isinstance(b, dict) and str(b.get("text", "")).strip() and ids:
            sp = b.get("speaker") if b.get("speaker") in ids else ids[0]
            nb = {"text": str(b["text"])[:80], "speaker": sp, "side": b.get("side") if b.get("side") in SIDES else "up"}
            for k in ("at", "until"):
                if isinstance(b.get(k), (int, float)):
                    nb[k] = float(b[k])
            if b.get("tone") in ("say", "shout", "whisper", "think"):
                nb["tone"] = b["tone"]
            bubbles.append(nb)
    if bubbles:
        payload["bubbles"] = bubbles
    env_key = ENV_MAP.get(str(bg.get("env", "")))
    if env_key or vs.get("weather_fx") in WEATHER[1:]:
        payload["env"] = {"set": env_key or "village", "timeOfDay": "day",
                          "weather": vs.get("weather_fx") if vs.get("weather_fx") in WEATHER else "none"}
    mr = vs.get("map_route")
    if isinstance(mr, dict) and len(mr.get("from", [])) == 2 and len(mr.get("to", [])) == 2:
        payload["map"] = {"region": "bangladesh" if mr.get("region") == "bangladesh" else "world",
                          "route": {"from": [float(v) for v in mr["from"]], "to": [float(v) for v in mr["to"]],
                                    "vehicle": mr.get("vehicle") if mr.get("vehicle") in ("bus", "plane", "train", "car") else "car"}}
    if isinstance(vs.get("phone_ui"), str) and vs["phone_ui"].strip():
        payload["phoneText"] = vs["phone_ui"].strip()[:60]
    cam = vs.get("camera") if isinstance(vs.get("camera"), dict) else {}
    if cam.get("move") in ("zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "hold", "orbit", "handheld"):
        payload["camera"] = dict(vs.get("camera_studio") or {}, move=cam["move"], amount=float(cam.get("amount", 0.3)))
    # full studio direction from Model Controller (10 engines); the director validates and repairs everything
    for src, dst in list(ALIASES.items()) + [(k, k) for k in ENGINE_KEYS]:
        v = vs.get(src)
        if v not in (None, "", [], {}) and dst != "camera":
            if dst == "env" and isinstance(v, dict):
                payload["env"] = dict(payload.get("env", {}), **v)
            else:
                payload[dst] = v
    if isinstance(vs.get("bubbles_timed"), list):
        payload["bubbles"] = vs["bubbles_timed"][:6]
    if not payload.get("image"):
        say("scene %d: no usable AI picture (missing / blank) -> procedural backdrop" % idx)
    # v102: a scene with no picture and nothing else to draw rendered as an empty blue screen with only captions.
    # Give it the same narrator the Pillow fallback uses (lip-synced to the voice by voiceEnvelope).
    if not any(payload.get(k) for k in ("image", "characters", "edu", "physics", "map", "phoneText")):
        payload["characters"] = [{"id": "narrator", "role": "hero", "outfit": "shirt", "x": 0.5, "y": 0.85, "scale": 1.0, "facing": 1,
                                  "expression": "neutral", "speaking": True, "walking": False}]
        say("scene %d: nothing to draw -> default speaking narrator added" % idx)
    feeling_layer(payload, idx)
    return payload, aud, dur, t0


def main():
    # The runner's /tmp holds the payloads of EVERY scene uploaded so far (/tmp/*.json), so sorted()[0] is
    # always scene 1. Use the scene this job was started for (worker.py sets MF_SCENE_IDX from the job id).
    files = sorted(glob.glob("/tmp/scene_*_payload.json"), key=lambda p: int(re.search(r"scene_(\d+)_payload", p).group(1)))
    if not files:
        say("no payload, Pillow engine will run")
        return 0
    want = os.environ.get("MF_SCENE_IDX", "").strip()
    if want.isdigit() and os.path.exists("/tmp/scene_%s_payload.json" % want):
        idx = int(want)
    else:
        idx = int(re.search(r"scene_(\d+)_payload", files[-1]).group(1))   # fallback: newest scene, never scene 1
    try:
        payload, audio, dur, t0 = build_payload(idx)
    except Exception as e:
        say("scene %d payload build failed (%s), Pillow engine will run" % (idx, e))
        return 0
    pp = "/tmp/node_scene_%d.json" % idx
    out = "/tmp/scene_%d_anim.mp4" % idx
    json.dump(payload, open(pp, "w", encoding="utf-8"), ensure_ascii=False)
    if not os.path.exists(CLI):
        say("render_cli.mjs missing at " + CLI + ", Pillow engine will run")
        return 0
    if shutil.which("node") is None:
        say("node not on PATH, Pillow engine will run")
        return 0
    try:
        for f in glob.glob("/tmp/scene_%d_sfx_*.mp3" % idx):     # per-cue effects made by the TTS stage -> where the audio mastering looks for them
            kind = os.path.basename(f)[len("scene_%d_sfx_" % idx):-4]
            try:
                shutil.copyfile(f, "/tmp/sfx_%s.mp3" % kind)
            except OSError:
                pass
        qa = "/tmp/scene_%d_qa.json" % idx
        rc = subprocess.run(["node", CLI, "--payload", pp, "--audio", audio, "--out", out, "--qa", qa], cwd=ROOT, timeout=1500).returncode
    except subprocess.TimeoutExpired:
        rc = -1
    if rc == 0 and os.path.exists(out) and os.path.getsize(out) > 0:
        json.dump({"engine": "remotion_node", "draws_card": True, "captions_burned": False, "offset": round(t0, 3), "trim": audio, "audio_mastered": True},
                  open("/tmp/scene_%d_anim.json" % idx, "w"))
        open(MARK, "w").write(str(idx))
        say("NODE_RENDER_OK scene %d (%.1fs)" % (idx, dur))
    else:
        say("NODE_RENDER_FAILED scene %d rc=%s, Pillow engine will run" % (idx, rc))
    return 0


if __name__ == "__main__":
    sys.exit(main())
