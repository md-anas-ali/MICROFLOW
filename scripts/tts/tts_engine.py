#!/usr/bin/env python3
"""MicroFlow TTS engine v94 (runs on the GitHub Actions runner via gh-render; the same file is the local fallback on Render).

Input : /tmp/tts_in_<idx>.json (written by the workflow node) or argv[1].
Output: /tmp/scene_<idx>.mp3            voice (narration + character dialogue, one file)
        /tmp/scene_<idx>_words.json     [[start, end, caption_token], ...]   word timestamps mapped onto the on-screen caption
        /tmp/scene_<idx>_dialogue.json  [{speaker, text, start, end, emotion, gender}]  per spoken line (drives lip-sync, panning, bubbles)
        /tmp/scene_<idx>_sfx.mp3        ElevenLabs sound effect for the scene (mixed by Make Clip)
        /tmp/scene_<idx>_sfx_<kind>.mp3 per-cue effects (collision, step, splash ...) used by the studio audio mastering
        /tmp/scene_<idx>_tts.meta.json  engine / voices / emotion profile actually used

Voices: ElevenLabs eleven_v3 (language_code=bn) is primary, ElevenLabs flash v2.5 is its second chance, Edge TTS is the backup.
Character dialogue (quoted lines inside the narration) gets its own voice per speaker: Edge bn-BD-PradeepNeural (male) and
bn-BD-NabanitaNeural (female), or the ElevenLabs voice ids ELEVENLABS_VOICE_ID_MALE / _FEMALE when configured.
Emotion modulation: ElevenLabs v3 audio tags + stability/style/speed, Edge rate/pitch/volume. Exit 1 only when no voice at all could be made
(and TTS_ALLOW_SILENT is not 1)."""
import asyncio, atexit, base64, glob, hashlib, json, os, random, re, shutil, socket, subprocess, sys, time
import urllib.error, urllib.parse, urllib.request

# ----------------------------------------------------------------------------------------------- spec
def load_spec():
    path = sys.argv[1] if len(sys.argv) > 1 else ""
    if not path:
        hits = sorted(glob.glob("/tmp/tts_in_*.json"), key=os.path.getmtime)
        path = hits[-1] if hits else ""
    if not path or not os.path.exists(path):
        print("TTS_SPEC_MISSING")
        sys.exit(1)
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


SPEC = load_spec() if __name__ == "__main__" else {}
IDX = int(SPEC.get("idx", 1) or 1)
CAPTION_TEXT = str(SPEC.get("caption", "")).strip()
TEXT = (str(SPEC.get("text", "")).strip() or CAPTION_TEXT)
TTS_COUNTS = str(SPEC.get("counts", "")).strip()
SFX_PROMPT = str(SPEC.get("sfx_prompt", "")).strip()
CHARS = [c for c in (SPEC.get("characters") or []) if isinstance(c, dict)]
BUBBLES = [b for b in (SPEC.get("bubbles") or []) if isinstance(b, dict)]
SCENE_EMOTION = str(SPEC.get("emotion", "") or "").lower()
SFX_CUES = [c for c in (SPEC.get("sfx_cues") or []) if isinstance(c, dict)]
WC = len(TEXT.split())

OUT = "/tmp/scene_%d.mp3" % IDX
WORDS = "/tmp/scene_%d_words.json" % IDX
DIALOGUE = "/tmp/scene_%d_dialogue.json" % IDX
META = "/tmp/scene_%d_tts.meta.json" % IDX
KEY_FILE = "/tmp/scene_%d_tts.key" % IDX
SFX_OUT = "/tmp/scene_%d_sfx.mp3" % IDX
CHOICE_FILE = "/tmp/voice_choice.txt"
OFFLINE_CHOICE_FILE = "/tmp/voice_offline_choice.txt"
CACHE_FILE = "/tmp/edge_voices_cache.json"
EL_OFF_FLAG = "/tmp/el_off.flag"

LOCALES = [x.strip() for x in os.environ.get("MICROFLOW_TTS_LOCALES", "bn-BD").split(",") if x.strip()] or ["bn-BD"]
MALE_VOICE, FEMALE_VOICE = "bn-BD-PradeepNeural", "bn-BD-NabanitaNeural"
FALLBACK_VOICES = [MALE_VOICE, FEMALE_VOICE]
OFFLINE_VOICES = ["bn"]
ALLOW_SILENT = os.environ.get("TTS_ALLOW_SILENT", "").strip() == "1"
MULTI = os.environ.get("TTS_MULTI_VOICE", "1").strip() != "0"

# ElevenLabs keys: ELEVENLABS_API_KEY may hold several keys separated by comma / semicolon / space / newline.
# A key that is rejected (401/402/403 - bad key, no credits) is dropped; the next key is tried. ElevenLabs is switched
# off for the video only when no key is left. 429/5xx make a key rest for a while.
_EL_DEAD, _EL_COOL, _EL_STRIKES, _EL_RR = set(), {}, {}, [0]
EL_DEAD_FILE = "/tmp/el_dead_keys.txt"      # scenes run as separate processes: remember rejected keys (hash only)


def _el_h(key):
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _el_load_dead():
    try:
        return set(open(EL_DEAD_FILE).read().split())
    except OSError:
        return set()


def el_keys():
    out = []
    for k in re.split(r"[,;\s]+", os.environ.get("ELEVENLABS_API_KEY", "")):
        k = k.strip().strip("\"'")
        if k and k not in out:
            out.append(k)
    return out


def el_usable():
    now = time.time()
    dead_h = _el_load_dead()
    ok = [k for k in el_keys() if k not in _EL_DEAD and _el_h(k) not in dead_h and _EL_COOL.get(k, 0) <= now]
    if len(ok) > 1:
        i = _EL_RR[0] % len(ok)
        _EL_RR[0] += 1
        ok = ok[i:] + ok[:i]
    return ok


def el_mark(key, code):
    if code in (401, 402, 403):
        _EL_DEAD.add(key)
        try:
            with open(EL_DEAD_FILE, "a") as fh:
                fh.write(_el_h(key) + "\n")
        except OSError:
            pass
    elif code == 429 or code >= 500:
        n = _EL_STRIKES.get(key, 0) + 1
        _EL_STRIKES[key] = n
        _EL_COOL[key] = time.time() + min(60 * 2 ** (n - 1), 900)


def el_any_alive():
    dead_h = _el_load_dead()
    return any(k not in _EL_DEAD and _el_h(k) not in dead_h for k in el_keys())


def el_request(url, payload, timeout):
    """POST with each usable key in turn -> (code, data) of the first non-key-related answer, else of the last failure."""
    code, data = 0, b""
    for key in el_usable():
        req = urllib.request.Request(url, data=payload, method="POST", headers={"xi-api-key": key, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as he:
            code = he.code
            try:
                data = he.read()[:300]
            except Exception:
                data = b""
            if code in (401, 402, 403, 429) or code >= 500:
                el_mark(key, code)
                say("ELEVENLABS_KEY_%s_ROTATING" % code)
                continue
            return code, data
        except Exception as e:
            return 0, ("%s: %s" % (type(e).__name__, str(e)[:150])).encode("utf-8", "ignore")
    if not code:
        return 429, b"no usable ElevenLabs key (all rejected or resting)"
    return code, data


EL_KEY = ",".join(el_keys())
EL_VOICE = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
EL_VOICE_M = os.environ.get("ELEVENLABS_VOICE_ID_MALE", "").strip() or EL_VOICE
EL_VOICE_F = os.environ.get("ELEVENLABS_VOICE_ID_FEMALE", "").strip() or EL_VOICE
EL_MODEL = os.environ.get("ELEVENLABS_MODEL", "").strip() or "eleven_v3"
EL_FALLBACK_MODEL = os.environ.get("ELEVENLABS_FALLBACK_MODEL", "").strip() or "eleven_flash_v2_5"
EL_BASE = os.environ.get("ELEVENLABS_BASE_URL", "").strip().rstrip("/") or "https://api.elevenlabs.io"
EL_LANG = os.environ.get("ELEVENLABS_LANGUAGE", "bn").strip()
EL_ON = bool(EL_KEY and EL_VOICE)


def say(msg):
    print(msg, flush=True)


def run(cmd, timeout=90):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def rm(*paths):
    for p in paths:
        try:
            os.remove(p)
        except OSError:
            pass


def duration_of(path):
    try:
        return float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path]).stdout.strip() or 0)
    except (ValueError, subprocess.SubprocessError):
        return 0.0


def valid_audio(path, min_dur=0.3, min_db=-50.0):
    """A real, audible audio file: not an API error body, decodable, long enough, not silent."""
    if not (os.path.exists(path) and os.path.getsize(path) > 0):
        return False
    with open(path, "rb") as fh:
        if fh.read(1) == b"{":
            return False
    if not run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_name", "-of", "csv=p=0", path]).stdout.strip():
        return False
    if duration_of(path) < min_dur:
        return False
    m = re.search(r"max_volume: (-?[0-9.]+)", run(["ffmpeg", "-i", path, "-af", "volumedetect", "-f", "null", "-"]).stderr)
    return (float(m.group(1)) if m else -99.0) > min_db


def valid_mp3():
    return valid_audio(OUT, 1.0)


# ----------------------------------------------------------------------------------------------- emotion profiles
# el_stab is snapped to the 3 discrete values eleven_v3 accepts (0.0 creative, 0.5 natural, 1.0 robust).
PROFILES = {
    "calm":     dict(tag="", stab=0.5, style=0.25, speed=1.0, rate=0, pitch=0, vol=0),
    "educational": dict(tag="", stab=0.5, style=0.2, speed=1.0, rate=0, pitch=0, vol=0),
    "excited":  dict(tag="[excited]", stab=0.0, style=0.65, speed=1.08, rate=12, pitch=6, vol=4),
    "joy":      dict(tag="[happy]", stab=0.0, style=0.6, speed=1.05, rate=8, pitch=5, vol=3),
    "sad":      dict(tag="[sad]", stab=1.0, style=0.2, speed=0.92, rate=-12, pitch=-6, vol=-4),
    "angry":    dict(tag="[angry]", stab=0.0, style=0.75, speed=1.06, rate=10, pitch=-2, vol=8),
    "tense":    dict(tag="[nervous]", stab=0.5, style=0.5, speed=1.0, rate=-4, pitch=-3, vol=0),
    "whisper":  dict(tag="[whispers]", stab=1.0, style=0.1, speed=0.94, rate=-10, pitch=-4, vol=-10),
    "shout":    dict(tag="[shouting]", stab=0.0, style=0.8, speed=1.08, rate=12, pitch=3, vol=10),
    "curious":  dict(tag="[curious]", stab=0.5, style=0.4, speed=1.02, rate=2, pitch=4, vol=0),
}
ALIAS = {"shock": "excited", "suspense": "tense", "awe": "calm", "dramatic": "tense", "happy": "joy", "fear": "tense", "scared": "tense",
         "surprised": "excited", "worried": "tense", "thinking": "calm", "neutral": "calm"}
SAD_RE = re.compile("মৃত্যু|কান্না|দুঃখ|হারিয়ে|কষ্ট")
ANGRY_RE = re.compile("রাগ|ক্ষোভ|চিৎকার")
JOY_RE = re.compile("আনন্দ|খুশি|জয়|হাসি|দারুণ")
WHISPER_RE = re.compile("ফিসফিস|স্বরে নিচু")


def profile_name(label):
    label = (label or "").lower().strip()
    label = ALIAS.get(label, label)
    return label if label in PROFILES else "calm"


def segment_emotion(text, speaker_is_dialogue):
    """Per-line emotion from punctuation and keywords; falls back to the scene emotion."""
    t = text.strip()
    if WHISPER_RE.search(t):
        return "whisper"
    if t.endswith("!") or t.endswith("!”") or "!!" in t:
        return "shout" if ANGRY_RE.search(t) else "excited"
    if ANGRY_RE.search(t):
        return "angry"
    if SAD_RE.search(t):
        return "sad"
    if JOY_RE.search(t):
        return "joy"
    if speaker_is_dialogue and (t.endswith("?") or t.endswith("?”")):
        return "curious"
    return profile_name(SCENE_EMOTION)


# ----------------------------------------------------------------------------------------------- speakers + segmentation
QUOTE_RE = re.compile("[“‘\"']([^”’\"']{2,}?)[”’\"']")


def gender_of(c):
    g = str(c.get("gender", "")).lower()
    if g in ("male", "female"):
        return g
    return "female" if c.get("role") == "female" else "male"


def tokens(s):
    return set(re.sub(r"[^\wঀ-৿]+", " ", s).split())


def split_segments(text):
    """[(kind, text)] where kind is 'narrator' or 'dialogue'. Quoted lines inside the narration become dialogue."""
    segs, pos = [], 0
    for m in QUOTE_RE.finditer(text):
        before = text[pos:m.start()].strip()
        if before:
            segs.append(["narrator", before])
        segs.append(["dialogue", m.group(1).strip()])
        pos = m.end()
    tail = text[pos:].strip()
    if tail:
        segs.append(["narrator", tail])
    return segs or [["narrator", text]]


def assign_speakers(segs):
    """Give every dialogue segment a character: best token overlap with a dialogue bubble, else rotate through the cast."""
    speakers = [c for c in CHARS if c.get("id")]
    used, rot = set(), 0
    out = []
    for kind, txt in segs:
        if kind != "dialogue":
            out.append(dict(kind=kind, text=txt, speaker="narrator", gender=None, role=None))
            continue
        best, score = None, 0.0
        tt = tokens(txt)
        for i, b in enumerate(BUBBLES):
            if i in used:
                continue
            bt = tokens(str(b.get("text", "")))
            s = len(tt & bt) / float(len(tt | bt) or 1)
            if s > score:
                best, score = i, s
        sp = None
        if best is not None and score >= 0.25:
            used.add(best)
            sid = str(BUBBLES[best].get("speaker", ""))
            sp = next((c for c in speakers if c.get("id") == sid), None)
        if sp is None and speakers:
            # alternate speakers so two consecutive quotes are never the same voice
            sp = speakers[rot % len(speakers)]
            rot += 1
            if out and out[-1].get("speaker") == sp.get("id") and len(speakers) > 1:
                sp = speakers[rot % len(speakers)]
                rot += 1
        if sp is None:
            g = "female" if (sum(1 for s in out if s["kind"] == "dialogue") % 2) else "male"
            out.append(dict(kind="dialogue", text=txt, speaker="voice_%s" % g, gender=g, role=None))
        else:
            out.append(dict(kind="dialogue", text=txt, speaker=str(sp.get("id")), gender=gender_of(sp), role=sp.get("role")))
    return out


# ----------------------------------------------------------------------------------------------- Edge voice pool (per video persistence)
def load_pool():
    voices = []
    try:
        if os.path.exists(CACHE_FILE) and time.time() - os.path.getmtime(CACHE_FILE) < 86400:
            with open(CACHE_FILE) as fh:
                voices = json.load(fh)
        if not voices:
            async def _fetch():
                import edge_tts
                return await edge_tts.list_voices()
            got = asyncio.run(asyncio.wait_for(_fetch(), 15))
            voices = [{"n": v["ShortName"], "l": v.get("Locale", ""), "g": v.get("Gender", "")} for v in got]
            with open(CACHE_FILE, "w") as fh:
                json.dump(voices, fh)
    except Exception as e:
        say("VOICE_LIST_FETCH_FAILED: %s" % str(e)[:150])
        voices = []
    pool = [v["n"] for v in voices if any(v["l"].startswith(p) for p in LOCALES)]
    return pool or list(FALLBACK_VOICES)


def pick_narrator_voice():
    """One Edge narrator voice + speed per VIDEO (scene 1 picks, later scenes reuse)."""
    if IDX != 1:
        try:
            with open(CHOICE_FILE) as fh:
                v, r = fh.read().strip().split("|")
            if v:
                return v, r
        except Exception:
            pass
    v = random.choice(load_pool())
    r = "%+d%%" % 5
    try:
        with open(CHOICE_FILE, "w") as fh:
            fh.write("%s|%s" % (v, r))
    except OSError:
        pass
    return v, r


def edge_voice_for(gender):
    pool = load_pool() if gender is None else FALLBACK_VOICES
    if gender == "female":
        return FEMALE_VOICE
    if gender == "male":
        return MALE_VOICE
    return pool[0]


# ----------------------------------------------------------------------------------------------- ElevenLabs
def el_call(url, payload, timeout):
    return el_request(url, payload, timeout)


def snap_stability(v, model):
    if model != "eleven_v3":
        return v
    return min((0.0, 0.5, 1.0), key=lambda x: abs(x - v))


def el_words(al):
    """Word timings from character alignment. Text inside [audio tags] is dropped (v3 tags are not spoken)."""
    ch, st, en = al.get("characters") or [], al.get("character_start_times_seconds") or [], al.get("character_end_times_seconds") or []
    if not (len(ch) == len(st) == len(en)):
        return []
    out, cur, ws, we, depth = [], [], None, None, 0
    for i, c in enumerate(ch):
        if c == "[":
            depth += 1
            continue
        if c == "]":
            depth = max(0, depth - 1)
            continue
        if depth:
            continue
        if c.isspace():
            if cur:
                out.append([round(ws, 3), round(we, 3), "".join(cur)])
                cur, ws = [], None
            continue
        if ws is None:
            ws = st[i]
        we = en[i]
        cur.append(c)
    if cur:
        out.append([round(ws, 3), round(we, 3), "".join(cur)])
    return out


def el_synth(text, voice_id, model_id, prof, outfile, use_tag=True):
    """-> list of words (maybe empty) on success, None on failure. 401/402/403 disables ElevenLabs for the rest of the video."""
    tag = prof["tag"] if (use_tag and model_id == "eleven_v3") else ""
    vs = {"stability": snap_stability(prof["stab"], model_id), "similarity_boost": 0.78, "style": prof["style"], "use_speaker_boost": True, "speed": prof["speed"]}
    for env, key in (("ELEVENLABS_STABILITY", "stability"), ("ELEVENLABS_SIMILARITY", "similarity_boost"), ("ELEVENLABS_STYLE", "style"), ("ELEVENLABS_SPEED", "speed")):
        raw = os.environ.get(env, "").strip()
        if raw:
            try:
                vs[key] = float(raw)
            except ValueError:
                pass
    body = {"text": ("%s %s" % (tag, text)).strip(), "model_id": model_id, "voice_settings": vs}
    if EL_LANG and EL_LANG.lower() not in ("none", "auto", "off", "0"):
        body["language_code"] = EL_LANG
    payload = json.dumps(body).encode("utf-8")
    root = "%s/v1/text-to-speech/%s" % (EL_BASE, urllib.parse.quote(voice_id, safe=""))
    q = "?output_format=mp3_44100_128"
    plans = []
    if os.environ.get("ELEVENLABS_TIMESTAMPS", "1").strip() != "0":
        plans.append(("ts", root + "/with-timestamps" + q))
    plans.append(("plain", root + q))
    for kind, url in plans:
        for attempt in (1, 2):
            code, data = el_call(url, payload, 90)
            if code == 200 and data:
                if kind == "ts":
                    try:
                        j = json.loads(data.decode("utf-8"))
                        with open(outfile, "wb") as f:
                            f.write(base64.b64decode(j["audio_base64"]))
                        return el_words(j.get("alignment") or j.get("normalized_alignment") or {})
                    except Exception as e:
                        say("ELEVENLABS_TS_PARSE_FAILED: %s" % str(e)[:120])
                        break
                with open(outfile, "wb") as f:
                    f.write(data)
                return []
            say("ELEVENLABS_%s_HTTP_%s_try%d_%s: %s" % (kind.upper(), code, attempt, model_id, data[:200].decode("utf-8", "ignore").replace("\n", " ")))
            if code in (401, 402, 403) and not el_any_alive():
                try:
                    open(EL_OFF_FLAG, "w").write(str(code))
                except OSError:
                    pass
                say("ELEVENLABS_DISABLED_FOR_THIS_VIDEO_CHECK_KEY_PLAN_OR_CREDITS")
                return None
            if code in (400, 404, 422):
                break
            if attempt == 1:
                time.sleep(3)
    return None


def el_available():
    return EL_ON and not os.path.exists(EL_OFF_FLAG)


def synth_el(text, voice_id, prof, outfile):
    models = [EL_MODEL] if EL_MODEL == EL_FALLBACK_MODEL else [EL_MODEL, EL_FALLBACK_MODEL]
    for m in models:
        words = el_synth(text, voice_id, m, prof, outfile)
        if words is not None and valid_audio(outfile):
            say("TTS_ELEVENLABS_MODEL_%s" % m)
            return words, "elevenlabs:" + m
        rm(outfile)
        say("ELEVENLABS_MODEL_%s_FAILED_TRYING_NEXT" % m)
        if not el_available():
            break
    return None, ""


# ----------------------------------------------------------------------------------------------- Edge TTS
async def _edge(text, voice, rate, pitch, volume, outfile):
    import edge_tts
    com = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch, volume=volume, boundary="WordBoundary")
    got = []
    with open(outfile, "wb") as f:
        async for ch in com.stream():
            kind = ch.get("type")
            if kind == "audio":
                f.write(ch["data"])
            elif kind == "WordBoundary":
                s = ch["offset"] / 10000000.0
                got.append([round(s, 3), round(s + ch["duration"] / 10000000.0, 3), ch["text"]])
    return got


def synth_edge(text, voice, base_rate_pct, prof, outfile, pitch_extra=0):
    rate = "%+d%%" % max(-50, min(60, base_rate_pct + prof["rate"]))
    pitch = "%+dHz" % (prof["pitch"] + pitch_extra)
    volume = "%+d%%" % prof["vol"]
    for v in ([voice] if voice == MALE_VOICE else [voice, MALE_VOICE]):
        for attempt in (1, 2, 3):
            try:
                words = asyncio.run(asyncio.wait_for(_edge(text, v, rate, pitch, volume, outfile), 60))
            except Exception as e:
                words = []
                say("EDGE_FAILED_%s_try%d: %s: %s" % (v, attempt, type(e).__name__, str(e)[:160]))
            if valid_audio(outfile):
                return words, "edge:" + v
            rm(outfile)
            if attempt < 3:
                time.sleep(attempt * 2)
    return None, ""


def synth_edge_cli(text, voice, rate_pct, outfile):
    txt = "/tmp/tts_text_%d.txt" % IDX
    with open(txt, "w", encoding="utf-8") as f:
        f.write(text + "\n")
    try:
        run(["edge-tts", "--rate=%+d%%" % rate_pct, "--voice", voice, "--file", txt, "--write-media", outfile], timeout=90)
    except Exception as e:
        say("EDGE_CLI_FAILED: %s" % str(e)[:150])
    rm(txt)
    return valid_audio(outfile)


# ----------------------------------------------------------------------------------------------- caption word mapping (unchanged semantics)
def fix_words(words):
    """Timings come back for the SPOKEN words; captions show the ORIGINAL tokens (digits kept)."""
    try:
        cap = CAPTION_TEXT.split()
        cnt = [int(x) for x in TTS_COUNTS.split(",") if x.strip()] if TTS_COUNTS else []
        if not words or not cap:
            return words
        if cnt and len(cnt) == len(cap) and sum(cnt) == len(words) and any(c != 1 for c in cnt):
            out, i = [], 0
            for tok, c in zip(cap, cnt):
                chunk = words[i:i + c]
                i += c
                out.append([chunk[0][0], chunk[-1][1], tok])
            return out
        if len(words) == len(cap):
            return [[w[0], w[1], tok] for w, tok in zip(words, cap)]
        if TEXT == CAPTION_TEXT:
            return words
        m, n = len(words), len(cap)
        out = []
        if m >= n:
            for j, tok in enumerate(cap):
                a = (j * m) // n
                b = max(a, ((j + 1) * m) // n - 1)
                out.append([words[a][0], words[b][1], tok])
        else:
            t0, t1 = float(words[0][0]), float(words[-1][1])
            lens = [max(1, len(t)) for t in cap]
            tot, acc = float(sum(lens)), 0.0
            for tok, L in zip(cap, lens):
                s0 = t0 + (t1 - t0) * acc / tot
                acc += L
                out.append([round(s0, 3), round(t0 + (t1 - t0) * acc / tot, 3), tok])
        say("TTS_WORD_COUNT_MISMATCH_spoken_%d_caption_%d_MAPPED_PROPORTIONALLY" % (m, n))
        return out
    except Exception:
        return words


def estimate_words(total):
    cap = CAPTION_TEXT.split() or TEXT.split()
    if not cap or total <= 0:
        return []
    lens = [max(1, len(t)) for t in cap]
    tot, acc, out = float(sum(lens)), 0.0, []
    for tok, L in zip(cap, lens):
        s0 = total * acc / tot
        acc += L
        out.append([round(s0, 3), round(total * acc / tot, 3), tok])
    return out


# ----------------------------------------------------------------------------------------------- SFX (scene ambience + per-cue effects)
def sfx_request(prompt, dur, outfile):
    words = re.sub(r"[^A-Za-z ]+", " ", prompt).split()[:7]
    if len(words) < 3:
        words = "soft cinematic whoosh with low rumble".split()
    payload = json.dumps({"text": " ".join(words), "duration_seconds": round(max(0.5, min(dur, 22.0)), 1), "prompt_influence": 0.4}).encode("utf-8")
    url = EL_BASE + "/v1/sound-generation?output_format=mp3_44100_128"
    for attempt in (1, 2):
        code, data = el_request(url, payload, 60)
        if code == 200 and data and len(data) > 2000 and data[:1] != b"{":
            with open(outfile, "wb") as fh:
                fh.write(data)
            return True
        say("SFX_HTTP_%s_try%d: %s" % (code, attempt, data[:160].decode("utf-8", "ignore").replace("\n", " ")))
        if code in (400, 401, 402, 403, 404, 422):
            break
        if attempt == 1:
            time.sleep(2)
    return False


_SFX_DONE = [False]


def make_sfx():
    if _SFX_DONE[0]:
        return
    _SFX_DONE[0] = True
    try:
        if os.environ.get("ELEVENLABS_SFX", "1").strip() == "0":
            return
        if not EL_KEY:
            say("SFX_SKIPPED_NO_ELEVENLABS_KEY")
            return
        if os.path.exists(EL_OFF_FLAG):
            say("SFX_SKIPPED_ELEVENLABS_DISABLED_FOR_THIS_VIDEO")
            return
        if not valid_mp3():
            return
        vd = duration_of(OUT) or 5.0
        try:
            cap = float(os.environ.get("ELEVENLABS_SFX_MAX_SECONDS", "6") or 6)
        except ValueError:
            cap = 6.0
        if not (os.path.exists(SFX_OUT) and os.path.getsize(SFX_OUT) > 2000):
            if sfx_request(SFX_PROMPT, max(1.0, min(cap, vd)), SFX_OUT):
                say("TTS_SFX_OK_%d" % IDX)
            else:
                rm(SFX_OUT)
        done = set()
        for cue in SFX_CUES[:6]:
            kind = re.sub(r"[^a-z_]", "", str(cue.get("on", "")).lower())
            if not kind or kind in done:
                continue
            done.add(kind)
            f = "/tmp/scene_%d_sfx_%s.mp3" % (IDX, kind)
            if os.path.exists(f) and os.path.getsize(f) > 2000:
                continue
            if sfx_request(str(cue.get("prompt", "")) or kind, 1.5, f):
                say("TTS_SFX_CUE_OK_%s" % kind)
            else:
                rm(f)
    except Exception as e:
        say("SFX_FAILED_%s" % str(e)[:120])


atexit.register(make_sfx)


# ----------------------------------------------------------------------------------------------- assembly
def to_wav(src, dst):
    return subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", src, "-ar", "44100", "-ac", "1", dst], capture_output=True).returncode == 0


def silence_wav(seconds, dst):
    return subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "%.3f" % seconds, dst], capture_output=True).returncode == 0


def assemble(parts, gaps):
    """parts: [wav paths]; gaps: seconds of silence before part i (gaps[0] ignored). -> (mp3 written, offsets, durations)."""
    lst, offsets, durs, t = [], [], [], 0.0
    work = []
    for i, p in enumerate(parts):
        if i > 0 and gaps[i] > 0:
            g = "/tmp/tts_gap_%d_%d.wav" % (IDX, i)
            silence_wav(gaps[i], g)
            work.append(g)
            lst.append(g)
            t += gaps[i]
        d = duration_of(p)
        offsets.append(t)
        durs.append(d)
        t += d
        lst.append(p)
    lf = "/tmp/tts_concat_%d.txt" % IDX
    with open(lf, "w") as fh:
        for p in lst:
            fh.write("file '%s'\n" % p)
    r = subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lf, "-c:a", "libmp3lame", "-b:a", "192k", OUT], capture_output=True)
    rm(lf, *work)
    return r.returncode == 0 and valid_mp3(), offsets, durs


def synth_plan(plan, narrator_voice, narrator_rate):
    """Synthesize every segment. Returns (all_words, dialogue_lines, engines_used, voices) or None if a segment failed everywhere."""
    wavs, seg_words, engines, voices = [], [], [], {}
    for i, seg in enumerate(plan):
        is_dlg = seg["kind"] == "dialogue"
        emo = segment_emotion(seg["text"], is_dlg)
        prof = PROFILES[emo]
        seg["emotion"] = emo
        raw = "/tmp/scene_%d_seg%d.mp3" % (IDX, i)
        words, engine = None, ""
        el_voice = (EL_VOICE_F if seg.get("gender") == "female" else EL_VOICE_M) if is_dlg else EL_VOICE
        if el_available() and el_voice:
            words, engine = synth_el(seg["text"], el_voice, prof, raw)
        if words is None:
            if is_dlg:
                voice, pitch_extra = edge_voice_for(seg.get("gender")), {"child": 24, "elder": -6}.get(seg.get("role"), 0)
            else:
                voice, pitch_extra = narrator_voice, 0
                if any(s["kind"] == "dialogue" for s in plan) and voice in (MALE_VOICE, FEMALE_VOICE) and any(edge_voice_for(s.get("gender")) == voice for s in plan if s["kind"] == "dialogue"):
                    pitch_extra = -8          # narrator must sound different from the characters
            rate_pct = int(re.sub(r"[^\-0-9]", "", narrator_rate) or 0)
            words, engine = synth_edge(seg["text"], voice, rate_pct, prof, raw, pitch_extra)
        if words is None:
            return None
        wav = "/tmp/scene_%d_seg%d.wav" % (IDX, i)
        if not to_wav(raw, wav):
            return None
        rm(raw)
        wavs.append(wav)
        seg_words.append(words)
        engines.append(engine)
        voices[seg["speaker"]] = engine
    gaps = [0.0] + [0.18 if plan[i]["speaker"] != plan[i - 1]["speaker"] else 0.08 for i in range(1, len(plan))]
    ok, offsets, durs = assemble(wavs, gaps)
    rm(*wavs)
    if not ok:
        return None
    all_words, lines = [], []
    for i, seg in enumerate(plan):
        ws = seg_words[i]
        if ws:
            all_words.extend([[round(w[0] + offsets[i], 3), round(w[1] + offsets[i], 3), w[2]] for w in ws])
        else:
            # engine gave no timings for this segment: spread its words evenly over the segment
            toks = seg["text"].split()
            n = max(1, len(toks))
            all_words.extend([[round(offsets[i] + durs[i] * k / n, 3), round(offsets[i] + durs[i] * (k + 1) / n, 3), t] for k, t in enumerate(toks)])
        lines.append(dict(speaker=seg["speaker"], text=seg["text"], start=round(offsets[i], 3), end=round(offsets[i] + durs[i], 3), emotion=seg["emotion"],
                          gender=seg.get("gender") or "narrator"))
    return all_words, lines, engines, voices


def last_resort(text, rate_pct):
    """edge-tts CLI -> espeak-ng -> (optional) silence."""
    voice = MALE_VOICE
    if synth_edge_cli(text, voice, rate_pct, OUT):
        say("TTS_EDGE_OK")
        return "edge-cli"
    rm(OUT)
    say("EDGE_FAILED_ALL_PATHS")
    try:
        socket.getaddrinfo("speech.platform.bing.com", 443)
        say("EDGE_DIAG_DNS_OK (reachable by name: likely blocked/rate-limited, or clock skew)")
    except Exception as e:
        say("EDGE_DIAG_DNS_FAILED: %s" % str(e)[:120])
    say("EDGE_DIAG_TIME_UTC_%s" % time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    say("TTS_ESPEAK_INSTALLED_%s" % bool(shutil.which("espeak-ng")))
    if shutil.which("espeak-ng"):
        ov = None
        if IDX != 1:
            try:
                ov = open(OFFLINE_CHOICE_FILE).read().strip()
            except OSError:
                ov = None
        if not ov or ov not in OFFLINE_VOICES:
            ov = random.choice(OFFLINE_VOICES)
            try:
                open(OFFLINE_CHOICE_FILE, "w").write(ov)
            except OSError:
                pass
        wav = "/tmp/scene_%d_espeak.wav" % IDX
        try:
            run(["espeak-ng", "-v", ov, "-s", "165", "-p", "45", "-w", wav, text], timeout=60)
            run(["ffmpeg", "-y", "-threads", "0", "-i", wav, "-c:a", "libmp3lame", "-b:a", "192k", OUT])
        except Exception as e:
            say("ESPEAK_FAILED: %s" % str(e)[:150])
        rm(wav)
        if valid_mp3():
            say("TTS_ESPEAK_FALLBACK_OK")
            return "espeak"
    rm(OUT)
    if not ALLOW_SILENT:
        say("TTS_NO_VOICE_STOPPING_RUN: Edge TTS and the offline voice both failed. Fix that, or set TTS_ALLOW_SILENT=1 to allow a silent video.")
        sys.exit(1)
    say("EDGE_FAILED_SILENT")
    sd = max(6.0, min(12.0, WC / 2.8))
    subprocess.run(["ffmpeg", "-y", "-threads", "0", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "%.1f" % sd, "-c:a", "libmp3lame", "-b:a", "192k", OUT], capture_output=True)
    say("TTS_SILENT_OK")
    return "silent"


def main():
    rm(DIALOGUE, META)
    if IDX == 1:
        rm(EL_OFF_FLAG, EL_DEAD_FILE)
    say("TTS_ELEVENLABS_%s" % ("ENABLED model=%s lang=%s" % (EL_MODEL, EL_LANG) if EL_ON else "NOT_CONFIGURED_USING_EDGE"))
    if WC < 1:
        say("TEXT_EMPTY_USING_SILENT")
        subprocess.run(["ffmpeg", "-y", "-threads", "0", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "6", "-c:a", "libmp3lame", "-b:a", "192k", OUT], capture_output=True)
        return 0
    narrator_voice, narrator_rate = pick_narrator_voice()
    segs = split_segments(TEXT) if MULTI else [["narrator", TEXT]]
    plan = assign_speakers(segs)
    multi = any(s["kind"] == "dialogue" for s in plan)
    if not multi:
        plan = [dict(kind="narrator", text=TEXT, speaker="narrator", gender=None, role=None)]
    say("TTS_PLAN segments=%d dialogue=%d narrator_voice=%s" % (len(plan), sum(1 for s in plan if s["kind"] == "dialogue"), "elevenlabs" if el_available() else narrator_voice))
    key = hashlib.sha1(("v94|%s|%s|%s|%s|%s|%s" % (EL_MODEL if EL_ON else "edge", EL_VOICE, narrator_voice, narrator_rate, MULTI, json.dumps(plan, ensure_ascii=False))).encode("utf-8")).hexdigest()
    try:
        same = open(KEY_FILE).read().strip() == key
    except OSError:
        same = False
    if same and valid_mp3() and os.path.exists(WORDS):
        say("TTS_REUSED_VALID_AUDIO")
        return 0
    rm(OUT, WORDS, KEY_FILE)

    res = synth_plan(plan, narrator_voice, narrator_rate)
    if res is None and len(plan) > 1:
        say("TTS_MULTI_VOICE_FAILED_RETRYING_AS_SINGLE_NARRATOR")
        plan = [dict(kind="narrator", text=TEXT, speaker="narrator", gender=None, role=None)]
        res = synth_plan(plan, narrator_voice, narrator_rate)
    if res is None:
        engine = last_resort(TEXT, 5)
        total = duration_of(OUT)
        words = estimate_words(total) if engine == "silent" else []
        meta = dict(engine=engine, segments=1, emotion=profile_name(SCENE_EMOTION))
        open(META, "w").write(json.dumps(meta))
        if words:
            open(WORDS, "w", encoding="utf-8").write(json.dumps(words, ensure_ascii=False))
        return 0
    words, lines, engines, voices = res
    words = fix_words(words) if words else words
    try:
        open(KEY_FILE, "w").write(key)
    except OSError:
        pass
    if words:
        with open(WORDS, "w", encoding="utf-8") as f:
            json.dump(words, f, ensure_ascii=False)
        say("TTS_WORD_TIMINGS_%d" % len(words))
    else:
        say("TTS_NO_WORD_TIMINGS_WILL_ESTIMATE")
    if multi:
        with open(DIALOGUE, "w", encoding="utf-8") as f:
            json.dump(lines, f, ensure_ascii=False)
        say("TTS_DIALOGUE_LINES_%d" % len(lines))
    with open(META, "w", encoding="utf-8") as f:
        json.dump(dict(engine=engines[0].split(":")[0], engines=sorted(set(engines)), voices=voices, segments=len(plan),
                       emotion=profile_name(SCENE_EMOTION), line_emotions=[l["emotion"] for l in lines]), f, ensure_ascii=False)
    say("TTS_ENGINE_OK_%s" % ",".join(sorted(set(engines))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
