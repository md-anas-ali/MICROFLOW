"""Zero-asset pipeline: free CLOUD models (6 tiers) write the script AND all the art code. No stock image, no library asset.

  script       research + hook-driven emotional / mysterious Bangla script + living dialogue
  voices       Edge-TTS, one distinct Bangla voice per character
  storyboard   scene split, staging, camera, SFX plan, art direction
  rigs         every character drawn from scratch: body, head, arm, 8 expressions, mouth, blink
  scene code   every scene: layered gradient background, vector props, acting, info cards, camera path, effects
  preflight    ONE still frame of every scene is rendered by Remotion first; a crash or a blank/flat picture is sent back to
               the model with the exact error, and the model fixes its own code (bounded)
  render       Remotion (Chromium) per scene; a scene whose render fails is sent back the same way
  QC           pixel + audio; only failing scenes are rewritten and re-rendered - AT MOST ONCE (STUDIO_SCENE_RETRIES is capped at 1)
  final        BGM mix, thumbnail, metadata

AI routing (see finder.py): Gemini -> Groq -> Cerebras -> Mistral -> OpenRouter :free -> Cloudflare Workers AI; when ALL of them are
exhausted, and only then, a small local Qwen3-4B is started as the last resort (never the old 14B). If even that cannot produce a
usable drawing, the scene is drawn by CODE (procedural.py) - still no stock asset - and the report says so.
Every cloud call is cut off after STUDIO_CALL_TIMEOUT seconds (60), so no step can hang for hours.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ROOT))

from studio import audio_mix, casting, modes, procedural, prompts_lib, qc, scene_code as SC, voice          # noqa: E402
from studio.common import PipelineError, env, env_int, log, truthy, write_json                              # noqa: E402
from studio.finder import Finder                                                                           # noqa: E402
from studio.local_models import MODEL_KEY, Manager                                                         # noqa: E402

MAX_QC_RETRIES = 1                       # hard ceiling: a scene is repaired at most ONCE, whatever the environment says


def qc_retries() -> int:
    """How many times a failing scene may be rewritten: STUDIO_SCENE_RETRIES, but NEVER more than MAX_QC_RETRIES (1)."""
    return max(0, min(env_int("STUDIO_SCENE_RETRIES", MAX_QC_RETRIES), MAX_QC_RETRIES))

BN = re.compile(r"[\u0980-\u09FF]")
HEXCOL = re.compile(r"^#[0-9a-fA-F]{6}$")
W, H, FPS = 1080, 1920, 30


def import_rfp(work: Path, scenes: int):
    os.environ["MF_WORK_DIR"] = str(work)
    os.environ["MF_SCENE_COUNT"] = str(scenes)
    import run_full_pipeline as rfp                                                           # noqa: WPS433
    return rfp


# ---------------------------------------------------------------- validators ----
def script_validator(n: int, wmin: int, wmax: int):
    def v(o):
        if not isinstance(o, dict):
            raise ValueError("not an object")
        cast = [c for c in (o.get("cast") or []) if isinstance(c, dict) and c.get("id")][:3]
        if not cast:
            raise ValueError("cast needs 1-3 characters")
        for i, c in enumerate(cast):
            c["id"] = f"c{i + 1}"
            c["tags"] = [str(t) for t in (c.get("tags") or [])][:5]
            c["look"] = str(c.get("look") or c.get("role") or "")[:160]
        ids = {c["id"] for c in cast}
        sc = o.get("scenes")
        if not isinstance(sc, list) or len(sc) != n:
            raise ValueError(f"need exactly {n} scenes")
        words, talk_scenes = 0, 0
        for i, s in enumerate(sc):
            nar = str(s.get("narration", "")).strip()
            dl = [d for d in (s.get("dialogue") or []) if isinstance(d, dict) and str(d.get("text", "")).strip()][:3]
            for d in dl:
                d["text"] = str(d["text"]).strip()
                if d.get("speaker") not in ids:
                    d["speaker"] = cast[0]["id"]
                if d.get("emotion") not in prompts_lib.EMOTIONS:
                    d["emotion"] = "neutral"
            if not nar and not dl:
                raise ValueError(f"scene {i + 1}: nothing is spoken")
            for t in [nar] + [d["text"] for d in dl]:
                if t and not BN.search(t):
                    raise ValueError(f"scene {i + 1}: text is not Bangla")
                if re.search(r"[0-9]", t):
                    raise ValueError(f"scene {i + 1}: digits in spoken text (write numbers as Bengali words)")
                words += len(t.split())
            talk_scenes += 1 if dl else 0
            s["narration"], s["dialogue"] = nar, dl
            s["beat"] = str(s.get("beat") or "")[:12]
            spoken = " ".join([nar] + [d["text"] for d in dl])
            s["keywords"] = [k for k in (str(x).strip() for x in (s.get("keywords") or [])) if k and k in spoken][:3]
        if not wmin <= words <= wmax:
            raise ValueError(f"total words {words} outside {wmin}-{wmax}")
        # ---- the hook: the first spoken line must grab within ~3 seconds
        first = (sc[0]["narration"] or sc[0]["dialogue"][0]["text"]).strip()
        if len(first.split()) > 12:
            raise ValueError(f"the FIRST spoken line has {len(first.split())} words: the hook must be at most 9 words so it is spoken in 3 seconds")
        if any(first.startswith(b) for b in prompts_lib.BORING_OPENERS):
            raise ValueError("the script starts with a greeting/intro: start inside the drama or with a shocking question instead")
        if n >= 4 and talk_scenes < max(2, n // 2):
            raise ValueError(f"only {talk_scenes} scenes have dialogue: make the characters talk to each other in at least {max(2, n // 2)} scenes")
        emos = {d["emotion"] for s in sc for d in s["dialogue"] if d["emotion"] != "neutral"}
        if n >= 4 and len(emos) < 3:
            raise ValueError(f"the dialogue shows only {len(emos)} different feelings: the characters must visibly feel at least 3 different emotions (e.g. surprised, scared, sad, laughing, angry, thinking) across the story")
        spoken_all = " ".join([s["narration"]] + [d["text"] for s in sc for d in s["dialogue"]])
        if n >= 4 and len(re.findall(r"[?!]|\.\.\.|…", spoken_all)) < max(2, n // 2):
            raise ValueError("the spoken text is too flat: use ? ! and ... so the voice can act (questions, gasps, pauses)")
        for k in ("title", "description", "thumbText"):
            if not str(o.get(k, "")).strip():
                raise ValueError(f"missing {k}")
        o["cast"], o["title"], o["thumbText"] = cast, str(o["title"]).strip()[:95], str(o["thumbText"]).strip()[:30]
        o["hook"] = first
        o["tags"] = [str(t) for t in (o.get("tags") or [])][:12] or ["বাংলা", "শর্টস"]
        return o
    return v


BEAT_SFX = {"hook": "impact", "curiosity": "whoosh", "tension": "heartbeat", "surprise": "rise", "heart": "ding", "payoff": "pop"}
SETTING_AMBIENT = {"rural_day": "birds", "rural_dusk": "wind", "night": "wind", "river": "water", "field": "wind", "city": "crowd"}


def board_validator(n: int, cast_ids: list[str], mode: str, beats: list[str] | None = None):
    base = modes.MODES[mode]["palette"]

    def v(o):
        if not isinstance(o, dict) or not isinstance(o.get("scenes"), list) or len(o["scenes"]) != n:
            raise ValueError(f"storyboard needs {n} scenes")
        st = o.get("style") if isinstance(o.get("style"), dict) else {}
        pal = dict(base)
        pal.update({k: x for k, x in (st.get("palette") or {}).items() if k in base and isinstance(x, str) and HEXCOL.match(x)})
        o["style"] = {"palette": pal, "mood": str(st.get("mood", ""))[:120]}
        for i, s in enumerate(o["scenes"]):
            s["scene"] = i + 1
            s["place"] = str(s.get("place") or s.get("intent") or "")[:240]
            if s.get("setting") not in SC.BG_KINDS:
                s["setting"] = modes.MODES[mode]["default_bg"]
            cam = s.get("camera") if isinstance(s.get("camera"), dict) else {}
            s["camera"] = {"move": cam.get("move") if cam.get("move") in SC.CAMS else "push_in", "zoom": SC._num(cam.get("zoom"), 1.0, 1.35, 1.12)}
            acts = []
            for a in (s.get("actors") or []):
                if isinstance(a, dict) and a.get("id") in cast_ids and all(a.get("id") != b["id"] for b in acts):
                    acts.append({"id": a["id"], "x": SC._num(a.get("x"), 0.15, 0.85, 0.5), "y": SC._num(a.get("y"), 0.55, 0.76, 0.68),
                                 "h": SC._num(a.get("h"), 0.28, 0.5, 0.4), "emotion": a.get("emotion") if a.get("emotion") in prompts_lib.EMOTIONS else "neutral", "flip": bool(a.get("flip"))})
            s["actors"] = acts
            s["props"] = [str(p)[:24] for p in (s.get("props") or [])][:4]
            s["graphic"] = s.get("graphic") if s.get("graphic") in ("none", "cards", "chart") else "none"
            s["sfx_plan"] = [{"cue": p["cue"], "at": SC._num(p.get("at"), 0.0, 1.0, 0.0), "gain": SC._num(p.get("gain"), 0.2, 0.8, 0.45)}
                             for p in (s.get("sfx_plan") or []) if isinstance(p, dict) and p.get("cue") in prompts_lib.SFX_NOW][:3]
            s["ambient"] = s.get("ambient") if s.get("ambient") in prompts_lib.sfx.AMBIENT else SETTING_AMBIENT.get(s["setting"])
            # a living soundscape: at least two cues per scene (a scene opener + a cue on its emotional beat), filled in by code if the model forgot
            have = {p["cue"] for p in s["sfx_plan"]}
            beat = (beats[i] if beats and i < len(beats) else "") or ""
            if len(s["sfx_plan"]) < 2:
                if i == 0 and "impact" not in have:
                    s["sfx_plan"].append({"cue": "impact", "at": 0.0, "gain": 0.5})
                elif "whoosh" not in have and i > 0:
                    s["sfx_plan"].append({"cue": "whoosh", "at": 0.0, "gain": 0.35})
                bc = BEAT_SFX.get(beat)
                if bc and bc not in {p["cue"] for p in s["sfx_plan"]}:
                    s["sfx_plan"].append({"cue": bc, "at": 0.55, "gain": 0.45})
            s["sfx_plan"] = s["sfx_plan"][:3]
            s["on_screen"] = str(s.get("on_screen") or "")[:30]
        return o
    return v


class _NullCtx:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False


class _LocalGuard:
    """The local last-resort model is started lazily by the Finder; whatever happens, it is stopped when the run ends."""

    def __init__(self, finder: Finder):
        self.f = finder

    def __enter__(self):
        return None

    def __exit__(self, *a):
        self.f.stop_local()
        return False


# ----------------------------------------------------------------- pipeline ----
class Pipeline:
    def __init__(self, args, rfp, finder: Finder, mgr: Manager | None, work: Path, out: Path):
        self.a, self.rfp, self.f, self.mgr, self.work, self.out = args, rfp, finder, mgr, work, out
        self.n, self.mode = args.scenes, args.mode
        self.runner = None                                   # the loaded local model (set in run)
        self.rigs: dict[str, dict] = {}
        self.scene_src: dict[int, str] = {}
        self.report = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "mode": self.mode, "stages": {}, "scenes": [], "limits": [], "models": {},
                       "assets": {"stock_or_library_assets_used": 0}}

    # ---- which model answers a stage: the cloud tiers decide (finder.py); the local model is only a lazy last resort
    def stage(self, name: str, fn, minutes: int = 0):
        self.report["models"][name] = "cloud tiers 1-6 (local Qwen3-4B only as last resort)" if self.local_on() else "cloud tiers 1-6"
        return fn()

    def local_on(self) -> bool:
        return self.mgr is not None and truthy("STUDIO_LOCAL_MODELS", True)

    @staticmethod
    def art_local() -> bool:
        """The 4B last-resort model may also write drawing code only when asked (it is slow and weak at it)."""
        return truthy("STUDIO_LOCAL_ART", False)

    # ---- stage: script
    def stage_script(self):
        sysm, user = prompts_lib.research(self.a.topic)

        def rv(o):
            if not isinstance(o, dict) or len([x for x in o.get("facts", []) if isinstance(x, dict)]) < 3:
                raise ValueError("need at least 3 facts")
        try:
            rs, who = self.f.ask("research", sysm, user, validate=rv, runner_ok=True, max_attempts=8, max_tokens=1800, repair_rounds=1)
            self.report["stages"]["research"] = who
        except PipelineError as e:
            self.report["limits"].append("research skipped: " + str(e)[:140])
            rs = {"angle": self.a.topic, "facts": []}
        wmin, wmax = env_int("STUDIO_WORDS_MIN", self.n * 16), env_int("STUDIO_WORDS_MAX", self.n * 30)
        sysm, user = prompts_lib.script(self.a.topic, self.mode, rs, self.n, wmin, wmax, [])
        obj, who = self.f.ask("script", sysm, user, validate=script_validator(self.n, wmin, wmax), runner_ok=True, max_attempts=12, max_tokens=3800, repair_rounds=2)
        self.report["stages"]["script"] = who
        return rs, obj

    # ---- voices (no LLM)
    def voices(self, script_obj):
        voices = casting.cast_voices([{"id": c["id"], "tags": c["tags"]} for c in script_obj["cast"]])
        res = []
        for i, s in enumerate(script_obj["scenes"]):
            lines = ([{"speaker": "narrator", "text": s["narration"]}] if s["narration"] else []) + [{"speaker": d["speaker"], "text": d["text"]} for d in s["dialogue"]]
            tl = casting.make_scene_voice(lines, voices, self.work / f"voice_{i}.wav", self.work / f"line_{i}.mp3")
            res.append(tl)
            log("voice", f"scene {i + 1}: {tl['dur']:.1f}s, {len(lines)} line(s), {', '.join(sorted(set(tl['sources'])))}")
        self.report["voices"] = voices
        return res

    # ---- stage: storyboard / art direction
    def stage_board(self, script_obj):
        cast_info = [{"id": c["id"], "name": c.get("name", ""), "tags": c["tags"], "look": c["look"]} for c in script_obj["cast"]]
        sysm, user = prompts_lib.storyboard(self.a.topic, self.mode, script_obj, cast_info, self.n)
        obj, who = self.f.ask("storyboard", sysm, user, validate=board_validator(self.n, [c["id"] for c in cast_info], self.mode, beats=[s.get("beat", "") for s in script_obj["scenes"]]), runner_ok=True, max_attempts=10, max_tokens=5000, repair_rounds=2)
        self.report["stages"]["storyboard"] = who
        return obj

    # ---- stage: characters drawn from scratch (body call, then faces call; procedural only if the model could not)
    def stage_rigs(self, script_obj, board):
        pal = board["style"]["palette"]
        for idx, c in enumerate(script_obj["cast"]):
            cid, tags = c["id"], c["tags"]
            holder: dict = {}

            def vb(o, cid=cid, tags=tags, idx=idx, holder=holder):
                rig = SC.build_rig(o, cid, tags, idx)
                holder["raw"] = {k: o.get(k) for k in ("skin", "hair", "body", "head", "front", "arm", "head_pivot", "arm_pivot")}
                return rig
            try:
                sysm, user = prompts_lib.rig_body(c, self.mode, pal)
                rig, who = self.f.ask("rig_body", sysm, user, validate=vb, runner_ok=self.art_local(), max_attempts=8, max_tokens=4200, repair_rounds=2)
                self.report["stages"].setdefault("rigs", {})[cid] = who
            except PipelineError as e:
                self.report["limits"].append(f"character {cid}: no model produced a usable drawing, drawn by code instead ({str(e)[:90]})")
                self.rigs[cid] = SC.build_rig(procedural.make_rig(cid, tags, idx), cid, tags, idx, source="procedural")
                continue
            if truthy("STUDIO_AI_FACES", True):
                def vf(o, cid=cid, tags=tags, idx=idx, holder=holder):
                    raw = dict(holder["raw"])
                    raw.update(faces=o.get("faces"), talk=o.get("talk"), blink=o.get("blink"))
                    return SC.build_rig(raw, cid, tags, idx)
                try:
                    sysm, user = prompts_lib.rig_faces(c, rig["skin"], holder["raw"].get("hair") or "#241611")
                    rig, who = self.f.ask("rig_faces", sysm, user, validate=vf, runner_ok=self.art_local(), max_attempts=8, max_tokens=3600, repair_rounds=2)
                    self.report["stages"].setdefault("faces", {})[cid] = who
                except PipelineError as e:
                    self.report["limits"].append(f"character {cid}: expressions drawn by code ({str(e)[:90]})")
            self.rigs[cid] = rig
            log("rig", f"{cid}: drawn by {rig['source']} ({rig['ai_faces']}/8 AI faces)")
        return self.rigs

    # ---- stage: one scene written from scratch
    def compose(self, i, board, script_obj, vo, fix="", prev=""):
        sb, pal = board["scenes"][i], board["style"]["palette"]
        ids = [a["id"] for a in sb["actors"]]
        narr = " ".join([script_obj["scenes"][i]["narration"]] + [d["text"] for d in script_obj["scenes"][i]["dialogue"]])
        notes = [{"id": c["id"], "look": c["look"]} for c in script_obj["cast"] if c["id"] in ids]
        prev_hint = board["scenes"][i - 1].get("place", "") if i else ""
        dur = vo["dur"] + 0.4
        sysm, user = prompts_lib.scene_code(self.mode, pal, sb, board["style"]["mood"], narr, notes, dur, prev_hint, fix, prev)
        scene, who = self.f.ask("scene_code", sysm, user, validate=lambda o: SC.build_scene(o, sb=sb, palette=pal, scene_idx=i, actor_ids=ids),
                                runner_ok=self.art_local(), max_attempts=8, max_tokens=5600, repair_rounds=2)
        self.report["stages"].setdefault("scene_code", {})[str(i + 1)] = who
        self.scene_src[i] = "ai"
        return scene

    def compose_or_fallback(self, i, board, script_obj, vo, fix="", prev=""):
        try:
            return self.compose(i, board, script_obj, vo, fix, prev)
        except PipelineError as e:
            self.report["limits"].append(f"scene {i + 1}: no model produced a valid scene; drawn by code instead ({str(e)[:90]})")
            self.scene_src[i] = "procedural"
            sb = board["scenes"][i]
            return SC.fallback_scene(sb=sb, palette=board["style"]["palette"], scene_idx=i, actor_ids=[a["id"] for a in sb["actors"]])

    @staticmethod
    def digest(scene: dict) -> str:
        """A short view of the previous scene for the repair prompt (the model sees what it wrote, not megabytes)."""
        return json.dumps({"background": [{"svg": l["svg"][:700], "depth": l["depth"]} for l in scene["bg"]], "props": [p["svg"][:300] for p in scene["props"]][:3],
                           "camera": scene["camera"]["keys"], "fx": scene["fx"]}, ensure_ascii=False)

    # ---- acting: the face of a speaker follows the feeling the script gave that line
    @staticmethod
    def line_emotions(script_obj: dict, vo: dict, i: int) -> dict[str, list[tuple[float, str]]]:
        """{actor id: [(second the line starts, emotion)]} from the script's dialogue and the real voice timeline."""
        dl = script_obj["scenes"][i]["dialogue"]
        lines = [ln for ln in vo["lines"] if ln["speaker"] != "narrator"]
        out: dict[str, list[tuple[float, str]]] = {}
        for d, ln in zip(dl, lines):
            if d.get("emotion") in prompts_lib.EMOTIONS:
                out.setdefault(d["speaker"], []).append((float(ln["start"]), d["emotion"]))
        return out

    @staticmethod
    def merge_emotions(track: list[dict], said: list[tuple[float, str]], dur: float) -> list[dict]:
        """Model-written expression keys + one key per spoken line (not neutral), time-sorted, no two equal neighbours."""
        keys = list(track) + [{"t": round(max(0.0, min(t, dur - 0.2)), 3), "e": e} for t, e in said if e != "neutral"]
        keys.sort(key=lambda k: k["t"])
        out: list[dict] = []
        for k in keys:
            if out and out[-1]["e"] == k["e"]:
                continue
            if out and abs(out[-1]["t"] - k["t"]) < 0.25:
                out[-1] = k                                  # two keys on top of each other: the later (the spoken one) wins
                continue
            out.append(k)
        return out or [{"t": 0.0, "e": "neutral"}]

    # ---- scene + voice + audio -> renderer payload
    def finalize(self, i, scene, board, vo, script_obj):
        sb, pal = board["scenes"][i], board["style"]["palette"]
        dur = round(vo["dur"] + 0.4, 3)
        sec = lambda f: round(SC._num(f, 0.0, 1.0, 0.0) * dur, 3)                                   # noqa: E731
        anim = lambda a: a                                                                          # noqa: E731
        actors = []
        said = self.line_emotions(script_obj, vo, i)
        for a in scene["actors"]:
            rig = self.rigs[a["id"]]
            track = [{"t": sec(k["at"]), "e": k["emotion"]} for k in a["track"]] or [{"t": 0.0, "e": a["emotion"]}]
            track = self.merge_emotions(track, said.get(a["id"], []), dur)
            actors.append({"id": a["id"], "x": a["x"], "y": a["y"], "h": a["h"], "flip": a["flip"], "enter": a["enter"], "gesture": a["gesture"], "emo": track, "rig": rig})
        props = [{**p, "from": sec(p["from"]), "to": min(dur, round(p["to"] * dur, 3)), "anim": anim(p["anim"])} for p in scene["props"]]
        cards = [{**c, "from": sec(c["from"])} for c in scene["cards"]]
        chart = {**scene["chart"], "from": sec(scene["chart"]["from"])} if scene["chart"] else None
        title = None
        if scene["title"]:
            title = {**scene["title"], "from": sec(scene["title"]["from"]), "to": round(scene["title"]["to"] * dur, 3)}
        elif sb["on_screen"] and BN.search(sb["on_screen"]):
            title = {"text": sb["on_screen"], "color": pal["ink"], "from": 0.2, "to": min(dur, 3.2)}
        cam = {"keys": [{"t": sec(k["at"]), "zoom": k["zoom"], "x": k["x"], "y": k["y"]} for k in scene["camera"]["keys"]], "shake": scene["camera"]["shake"]}
        pos = {a["id"]: a for a in actors}
        bubbles, speakers = [], []
        for ln in vo["lines"]:
            if ln["speaker"] == "narrator" or ln["speaker"] not in pos:
                continue
            a = pos[ln["speaker"]]
            bubbles.append({"x": a["x"], "y": a["y"] - a["h"] * 0.97, "text": ln["text"], "start": ln["start"], "end": ln["end"] + 0.1, "side": "left" if a["x"] > 0.5 else "right"})
            speakers.append({"actor": ln["speaker"], "start": ln["start"], "end": ln["end"]})
        if not truthy("STUDIO_BUBBLES", True):
            bubbles = []
        env_ = voice.envelope(self.work / f"voice_{i}.wav", FPS)
        m = modes.MODES[self.mode]
        scale = 0.5 if truthy("STUDIO_DRAFT") else 1
        payload = {"mode": self.mode, "w": int(W * scale), "h": int(H * scale), "durationSec": dur, "palette": pal, "bg": scene["bg"], "props": props, "actors": actors,
                   "cards": cards, "chart": chart, "title": title, "camera": cam, "fx": scene["fx"], "bubbles": bubbles, "subs": casting.subtitle_chunks(vo["lines"]),
                   "env": env_, "speakers": speakers, "filters": m["filters"], "fontFile": None, "source": scene.get("source", "ai")}
        pf = self.work / f"program_{i}.json"
        write_json(pf, payload)
        plan = [{"cue": p["cue"], "at": p["at"] * dur, "gain": p["gain"]} for p in sb["sfx_plan"]]
        mix = audio_mix.mix_scene(self.work / f"voice_{i}.wav", dur, plan, sb["ambient"], self.work / f"audio_{i}.wav", seed=i + 3)
        return {"program": pf, "dur": dur, "mix": mix}

    # ---- Remotion (one Chromium bundle is built once and reused by every call)
    def _node(self, jobs: list[dict], stills: bool) -> dict[str, str]:
        """Run render_lib.mjs. Returns {out_path: error_text} for the jobs that failed ('' never appears)."""
        jf, rep = self.work / ("jobs_still.json" if stills else "jobs.json"), self.work / "render_report.json"
        write_json(jf, jobs)
        rep.unlink(missing_ok=True)
        fdir = Path(env("MICROFLOW_FONT_DIR", str(ROOT / ".fonts")))
        font = next((str(p) for p in fdir.glob("*Bengali*.ttf")), None) or next((str(p) for p in fdir.glob("*.ttf")), None)
        cmd = (["node", str(ROOT / "video_engine" / "render_lib.mjs"), "--jobs", str(jf), "--report", str(rep), "--bundle-dir", str(self.work / "bundle")]
               + (["--font", font] if font else []) + (["--draft"] if truthy("STUDIO_DRAFT") else []) + (["--stills"] if stills else []))
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=env_int("STUDIO_RENDER_TIMEOUT", 1500))
        log("render", (r.stderr or "")[-1800:].strip().replace("\n", " | "))
        errs: dict[str, str] = {}
        if r.returncode == 4 or (r.returncode not in (0, 3) and not rep.exists()):
            fatal = ""
            try:
                fatal = json.loads(rep.read_text(encoding="utf-8")).get("fatal", "")
            except Exception:  # noqa: BLE001
                pass
            raise PipelineError("the renderer could not start (not a scene problem): " + (fatal or (r.stderr or r.stdout or "")[-1500:])[:1500])
        try:
            for j in json.loads(rep.read_text(encoding="utf-8")).get("jobs", []):
                if not j.get("ok"):
                    errs[j["out"]] = str(j.get("error") or "render failed")[:500]
        except Exception:  # noqa: BLE001 - no report: judge by the files
            pass
        return errs

    def preflight(self, idxs: list[int], info: dict) -> dict[int, str]:
        """ONE still frame per scene. Returns {scene: problem text} (renderer error, or a blank/flat picture)."""
        from PIL import Image
        import numpy as np
        jobs = [{"program": str(info[i]["program"]), "out": str(self.work / f"still_{i}.png"), "frame": int(info[i]["dur"] * FPS * 0.55)} for i in idxs]
        errs = self._node(jobs, stills=True)
        bad: dict[int, str] = {}
        for i, j in zip(idxs, jobs):
            if j["out"] in errs:
                bad[i] = "the renderer crashed on this scene: " + errs[j["out"]]
                continue
            p = Path(j["out"])
            if not p.exists():
                continue                                                   # preflight could not run: the full render will tell
            a = np.asarray(Image.open(p).convert("L").resize((270, 480)), dtype=np.float32)
            if a[40:380].std() < 9:
                bad[i] = "the picture is almost flat/blank: the background must fill the whole 540x960 canvas with contrasting gradient layers, shapes and details"
            elif float((a[40:380] > 245).mean()) > 0.9 or float((a[40:380] < 10).mean()) > 0.9:
                bad[i] = "the picture is almost all white or all black: use the palette, a visible sky/ground and light"
        return bad

    def render(self, idxs: list[int], info: dict) -> dict[int, str]:
        jobs = [{"program": str(info[i]["program"]), "out": str(self.work / f"anim_{i}.mp4")} for i in idxs]
        errs = self._node(jobs, stills=False)
        bad: dict[int, str] = {}
        for i, j in zip(idxs, jobs):
            anim = Path(j["out"])
            if j["out"] in errs or not anim.exists() or anim.stat().st_size < 2000:
                bad[i] = "the renderer crashed on this scene: " + errs.get(j["out"], "no video was produced")
                continue
            seg = self.work / f"seg_{i}.mp4"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(anim), "-i", str(self.work / f"audio_{i}.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                            "-vf", f"scale={W}:{H}", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{info[i]['dur']:.3f}", "-movflags", "+faststart", str(seg)], check=True, timeout=600)
        return bad

    # ---- QC (pixel + audio + structure; no vision model)
    def check(self, i, info, prog_scene):
        seg = self.work / f"seg_{i}.mp4"
        dur = qc.probe_duration(seg)
        frames = qc.extract_frames(seg, dur, 4, self.work)
        issues = qc.audio_issues(self.work / f"audio_{i}.wav", dur)
        from PIL import Image
        import numpy as np
        band_ok = False
        for f in frames:
            a = np.asarray(Image.open(f).convert("L").resize((270, 480)), dtype=np.float32)
            if a.std() < 6:
                issues.append({"type": "blank", "severity": "major", "detail": f"{f.name}: frame almost uniform"})
            band_ok = band_ok or a[372:430].std() >= 8
        if frames and not band_ok:
            issues.append({"type": "text_broken", "severity": "major", "detail": "subtitle band never visible"})
        if not prog_scene["actors"]:
            issues.append({"type": "wrong_content", "severity": "minor", "detail": "no character on stage"})
        major = [x for x in issues if x["severity"] == "major"]
        return {"pass": not major, "issues": issues, "fix_hint": "; ".join(x["detail"] for x in major)[:240]}

    # ---- main
    def run(self):
        w, out, n = self.work, self.out, self.n
        use_local = self.local_on()
        if use_local:
            holder: dict = {}

            def _factory():
                holder["r"] = self.mgr.start(MODEL_KEY)
                return holder["r"]
            self.f.set_local(_factory, lambda: self.mgr.stop(holder.pop("r", None)))
        ctx = _LocalGuard(self.f) if use_local else _NullCtx()
        retries = qc_retries()                                                                      # QC / repair rounds: at most ONE
        scenes: dict[int, dict] = {}
        info: dict[int, dict] = {}
        state = {"tries": {i: 0 for i in range(n)}, "qc": {}}
        with ctx as r:
            self.runner = r
            rs, script_obj = self.stage("script", self.stage_script)
            vo = self.voices(script_obj)
            board = self.stage("board", lambda: self.stage_board(script_obj))
            self.stage("rigs", lambda: self.stage_rigs(script_obj, board))
            write_json(out / "plan.json", {"research": rs, "script": script_obj, "storyboard": board, "rigs": {k: {kk: vv for kk, vv in v.items() if kk in ("source", "ai_faces", "skin")} for k, v in self.rigs.items()}})

            def build(i, fix="", prev=""):
                scenes[i] = self.compose_or_fallback(i, board, script_obj, vo[i], fix, prev)
                info[i] = self.finalize(i, scenes[i], board, vo[i], script_obj)

            def scenes_stage():
                for i in range(n):
                    build(i)
                # preflight: one still per scene; send crashes / blank pictures back to the model, bounded
                for rnd in range(retries + 1):
                    bad = self.preflight(list(range(n)), info)
                    log("preflight", f"round {rnd + 1}: {n - len(bad)}/{n} scenes OK" + (f"; sent back {[b + 1 for b in bad]}" if bad else ""))
                    if not bad:
                        break
                    if rnd == retries:
                        for i in bad:                                           # last resort: the scene is drawn by code
                            self.report["limits"].append(f"scene {i + 1}: still failing after {retries} repair(s) ({bad[i][:90]}); drawn by code instead")
                            sb = board["scenes"][i]
                            scenes[i] = SC.fallback_scene(sb=sb, palette=board["style"]["palette"], scene_idx=i, actor_ids=[a["id"] for a in sb["actors"]])
                            self.scene_src[i] = "procedural"
                            info[i] = self.finalize(i, scenes[i], board, vo[i], script_obj)
                        break
                    for i in bad:
                        state["tries"][i] += 1
                        try:
                            build(i, bad[i], self.digest(scenes[i]))
                        except Exception as e:  # noqa: BLE001
                            self.report["limits"].append(f"scene {i + 1}: repair failed ({type(e).__name__})")
                rendered_bad = self.render(list(range(n)), info)
                for rnd in range(retries):
                    if not rendered_bad:
                        break
                    log("render", f"scenes {[b + 1 for b in rendered_bad]} failed to render; sending the renderer error back to the model")
                    for i, err in rendered_bad.items():
                        state["tries"][i] += 1
                        try:
                            build(i, err, self.digest(scenes[i]))
                        except Exception as e:  # noqa: BLE001
                            self.report["limits"].append(f"scene {i + 1}: repair failed ({type(e).__name__})")
                    rendered_bad = self.render(list(rendered_bad), info)
                for i in rendered_bad:                                          # still not renderable: draw it by code and render that
                    sb = board["scenes"][i]
                    scenes[i] = SC.fallback_scene(sb=sb, palette=board["style"]["palette"], scene_idx=i, actor_ids=[a["id"] for a in sb["actors"]])
                    self.scene_src[i] = "procedural"
                    info[i] = self.finalize(i, scenes[i], board, vo[i], script_obj)
                    self.report["limits"].append(f"scene {i + 1}: render kept failing; drawn by code instead")
                if rendered_bad:
                    left = self.render(list(rendered_bad), info)
                    if left:
                        raise PipelineError(f"render of scene(s) {[x + 1 for x in left]} failed even with code-drawn art: {next(iter(left.values()))[:200]}")
                # QC of the finished clips
                for rnd in range(retries + 1):
                    bad = []
                    for i in range(n):
                        state["qc"][i] = self.check(i, info[i], scenes[i])
                        if not state["qc"][i]["pass"]:
                            bad.append(i)
                    log("qc", f"round {rnd + 1}: {n - len(bad)}/{n} scenes pass" + (f"; redo {[b + 1 for b in bad]}" if bad else ""))
                    if not bad or rnd == retries:
                        break
                    for i in bad:
                        state["tries"][i] += 1
                        try:
                            build(i, state["qc"][i]["fix_hint"] or "make the scene clearer and richer", self.digest(scenes[i]))
                            if self.render([i], info):
                                raise PipelineError("render failed")
                        except Exception as e:  # noqa: BLE001 - keep the previous clip and say so
                            self.report["limits"].append(f"scene {i + 1}: repair failed ({type(e).__name__}); previous clip kept")
            self.stage("scenes", scenes_stage)
            if self.f.local_tried:
                self.report["limits"].append("every cloud tier was exhausted at some point: the local Qwen3-4B last resort was started"
                                             + ("" if self.f.runner_url else f" but could not be used ({self.mgr.disabled.get(MODEL_KEY, 'see log')[:100]})"))
        for i in range(n):
            q = state["qc"].get(i, {"pass": None, "issues": []})
            self.report["scenes"].append({"scene": i + 1, "art": self.scene_src.get(i, "ai"), "regenerations": state["tries"][i], "pass": q["pass"], "issues": q["issues"], "mix": info[i]["mix"]})
            if q["pass"] is False:
                self.report["limits"].append(f"scene {i + 1}: accepted with issues after {state['tries'][i]} repair(s)")
        self.report["assets"].update(ai_characters=sum(1 for v in self.rigs.values() if v["source"] == "ai"), code_drawn_characters=sum(1 for v in self.rigs.values() if v["source"] != "ai"),
                                     ai_scenes=sum(1 for v in self.scene_src.values() if v == "ai"), code_drawn_scenes=sum(1 for v in self.scene_src.values() if v != "ai"))
        return self.assemble(script_obj)

    def assemble(self, script_obj):
        rfp, w, out = self.rfp, self.work, self.out
        joined = w / "joined.mp4"
        rfp.concat_segments([w / f"seg_{i}.mp4" for i in range(self.n)], joined)
        total = rfp.probe_duration(joined)
        bgm, credit = None, ""
        if not truthy("STUDIO_SYNTH_BGM"):
            try:
                bgm, credit = rfp.fetch_bgm(self.a.category or modes.MODES[self.mode]["bgm"])
            except Exception as e:  # noqa: BLE001
                log("bgm", f"CC0 search unavailable ({type(e).__name__}); synthesized pad")
        if bgm is None:
            bgm = w / "bgm_synth.wav"; rfp.synth_bgm(total, bgm)
        rfp.mix_and_normalize(joined, bgm, total, w / "mix_final.m4a")
        final = out / "final.mp4"
        rfp.mux_final(joined, w / "mix_final.m4a", final)
        raw = w / "thumb_raw.jpg"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{min(1.5, total / 3):.2f}", "-i", str(final), "-frames:v", "1", "-q:v", "2", str(raw)], timeout=60)
        if raw.exists():
            shutil.copy(raw, out / "thumb_src.jpg")
        rfp.make_thumb(raw if raw.exists() else None, script_obj["thumbText"], out / "thumb.jpg")
        (out / "bgm_credit.txt").write_text(credit or "", encoding="utf-8")
        fa = qc.audio_issues(final)
        self.report["final"] = {"seconds": round(total, 1), "audio_issues": fa, "bytes": final.stat().st_size}
        if any(x["severity"] == "major" for x in fa):
            raise PipelineError("final audio failed QC: " + "; ".join(x["detail"] for x in fa))
        desc = script_obj["description"].strip() + ("\n\nCredits: " + credit if credit else "")
        first = script_obj["scenes"][0]
        write_json(out / "studio_meta.json", {"__studio": True, "video_mode": self.mode, "title": script_obj["title"], "description": desc, "tags": script_obj["tags"], "thumbText": script_obj["thumbText"],
                                               "topic": self.a.topic, "hook": script_obj.get("hook") or (first["narration"] or first["dialogue"][0]["text"]),
                                               "hookOptions": [script_obj.get("hook") or script_obj["title"]], "titleOptions": [script_obj["title"]],
                                               "scenes": [{"text": " ".join([s["narration"]] + [d["text"] for d in s["dialogue"]]).strip(), "voice": s["narration"]} for s in script_obj["scenes"]], "bgmCredit": credit})
        self.report["ai"] = self.f.report()
        self.report["ok"] = True
        write_json(out / "qc_report.json", self.report)
        return 0


def run(args) -> int:
    if args.mode == "universal3d":                                    # photoreal Blender engine (auto-director: tech / nature / data / story)
        from studio import pipeline_blender
        return pipeline_blender.run(args)
    if args.mode == "explainer3d":                                    # 100% procedural Three.js explainer: its own pipeline
        from studio import pipeline3d
        return pipeline3d.run(args)
    for b in ("ffmpeg", "ffprobe", "node"):
        if not shutil.which(b):
            raise SystemExit(f"{b} not found")
    from studio.bundle import load_into_environ
    from studio.common import register_secrets_from_env
    if load_into_environ(env("MF_BUNDLE_FILE")):
        log("bundle", "values loaded from the encrypted bundle (never printed)")
    os.environ.setdefault("STUDIO_BACKUP_PROVIDERS", "google,groq,cerebras,mistral,openrouter,cloudflare")
    register_secrets_from_env()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    work = Path(env("MF_WORK_DIR") or Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "studio_work")
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    rfp = import_rfp(work, args.scenes)
    finder = Finder()
    mgr = Manager(Path(env("STUDIO_MODEL_DIR") or work))
    try:
        return Pipeline(args, rfp, finder, mgr, work, out).run()
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log("error", err)
        write_json(out / "qc_report.json", {"ok": False, "error": err[:800], "ai": finder.report(), "mode": args.mode})
        return 1
    finally:
        if not truthy("STUDIO_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)
