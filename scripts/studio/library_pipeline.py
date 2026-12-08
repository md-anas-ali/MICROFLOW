"""Library pipeline: 3 local open models, ready-made art libraries, two video modes.

  A  Gemma-3-12B     research + emotional Bangla script + character dialogue        (then unloaded)
     voices          Edge-TTS, one distinct Bangla voice per character
  B  Qwen3-14B       storyboard, scene split, camera zoom, SFX plan                 (then unloaded)
  C  Qwen3-8B        scene programs composed from the libraries (SVG + animation)   (stays for QC repairs)
     render          Remotion (Chromium) per scene, subtitles, bubbles, paper texture
     QC              pixel + audio (no vision model needed); only failing scenes are re-composed and re-rendered
     final           BGM mix, thumbnail, metadata
Any local model that cannot run falls back to the free Gemini / Groq backup (STUDIO_BACKUP_PROVIDERS, default google,groq).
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

from studio import audio_mix, casting, modes, prompts_lib, qc, scene_program, voice          # noqa: E402
from studio.assetlib import HEXCOL, Library                                                    # noqa: E402
from studio.common import PipelineError, env, env_int, log, truthy, write_json                  # noqa: E402
from studio.finder import Finder                                                               # noqa: E402
from studio.local_models import Manager                                                        # noqa: E402

BN = re.compile(r"[\u0980-\u09FF]")
W, H, FPS = 1080, 1920, 30
POSES = ["standing3", "standing12", "standing7", "standing5"]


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
        ids = {c["id"] for c in cast}
        sc = o.get("scenes")
        if not isinstance(sc, list) or len(sc) != n:
            raise ValueError(f"need exactly {n} scenes")
        words = 0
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
            s["narration"], s["dialogue"] = nar, dl
            spoken = " ".join([nar] + [d["text"] for d in dl])
            s["keywords"] = [k for k in (str(x).strip() for x in (s.get("keywords") or [])) if k and k in spoken][:3]
        if not wmin <= words <= wmax:
            raise ValueError(f"total words {words} outside {wmin}-{wmax}")
        for k in ("title", "description", "thumbText"):
            if not str(o.get(k, "")).strip():
                raise ValueError(f"missing {k}")
        o["cast"], o["title"], o["thumbText"] = cast, str(o["title"]).strip()[:95], str(o["thumbText"]).strip()[:30]
        o["tags"] = [str(t) for t in (o.get("tags") or [])][:12] or ["বাংলা", "শর্টস"]
        return o
    return v


def board_validator(n: int, cast_ids: list[str], mode: str):
    base = modes.MODES[mode]["palette"]

    def v(o):
        if not isinstance(o, dict) or not isinstance(o.get("scenes"), list) or len(o["scenes"]) != n:
            raise ValueError(f"storyboard needs {n} scenes")
        st = o.get("style") if isinstance(o.get("style"), dict) else {}
        pal = dict(base)
        pal.update({k: x for k, x in (st.get("palette") or {}).items() if k in base and isinstance(x, str) and HEXCOL.match(x)})
        o["style"] = {"palette": pal, "mood": str(st.get("mood", ""))[:80]}
        for i, s in enumerate(o["scenes"]):
            s["scene"] = i + 1
            if s.get("setting") not in scene_program.BG_KINDS:
                s["setting"] = modes.MODES[mode]["default_bg"]
            cam = s.get("camera") if isinstance(s.get("camera"), dict) else {}
            s["camera"] = {"move": cam.get("move") if cam.get("move") in scene_program.CAMS else "push_in", "zoom": scene_program._num(cam.get("zoom"), 1.0, 1.35, 1.12)}
            acts = []
            for a in (s.get("actors") or []):
                if isinstance(a, dict) and a.get("id") in cast_ids and all(a.get("id") != b["id"] for b in acts):
                    acts.append({"id": a["id"], "x": scene_program._num(a.get("x"), 0.12, 0.88, 0.5), "y": scene_program._num(a.get("y"), 0.45, 0.8, 0.62),
                                 "h": scene_program._num(a.get("h"), 0.3, 0.55, 0.4), "emotion": a.get("emotion") if a.get("emotion") in prompts_lib.EMOTIONS else "neutral", "flip": bool(a.get("flip"))})
            s["actors"] = acts
            s["props"] = [str(p)[:24] for p in (s.get("props") or [])][:4]
            s["sfx_plan"] = [{"cue": p["cue"], "at": scene_program._num(p.get("at"), 0.0, 1.0, 0.0), "gain": scene_program._num(p.get("gain"), 0.2, 0.8, 0.45)}
                             for p in (s.get("sfx_plan") or []) if isinstance(p, dict) and p.get("cue") in prompts_lib.SFX_NOW][:3]
            s["ambient"] = s.get("ambient") if s.get("ambient") in prompts_lib.sfx.AMBIENT else None
            s["on_screen"] = str(s.get("on_screen") or "")[:30]
        return o
    return v


# ------------------------------------------------------------------- helpers ----
def assign_art(cast: list[dict], lib: Library, mode: str) -> list[dict]:
    """Deterministic drawing for each character (no LLM): best tag overlap, all different."""
    out, used = [], set()
    roster = lib.peeps.get("roster", [])
    for i, c in enumerate(cast):
        tags = set(c.get("tags", []))
        if mode == "storybook" and roster:
            best = max((r for r in roster if r["id"] not in used) or roster, key=lambda r: (len(tags & set(r["tags"])), -roster.index(r)))
            used.add(best["id"])
            out.append({"id": c["id"], "name": c.get("name", ""), "tags": c.get("tags", []), "peep": best["id"]})
        else:
            pose = POSES[i % len(POSES)]
            out.append({"id": c["id"], "name": c.get("name", ""), "tags": c.get("tags", []), "pose": pose if lib.has("humaaans", pose) else "standing1", "variant": "abc"[i % 3]})
    return out


def actor_layer(a: dict, art: dict, mode: str) -> dict:
    base = {"x": a["x"], "y": a["y"], "h": a["h"], "anim": "float", "from": 0.0, "flip": a["flip"], "actor": a["id"]}
    if mode == "storybook":
        return {"type": "peep", "character": art["peep"], "emotion": a["emotion"], **base}
    return {"type": "asset", "lib": "humaaans", "id": art["pose"], "variant": art["variant"], **base}


class Pipeline:
    def __init__(self, args, rfp, finder: Finder, mgr: Manager | None, work: Path, out: Path):
        self.a, self.rfp, self.f, self.mgr, self.work, self.out = args, rfp, finder, mgr, work, out
        self.n, self.mode = args.scenes, args.mode
        self.lib = Library()
        self.report = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "mode": self.mode, "stages": {}, "scenes": [], "limits": [], "models": {}}

    # ---- run one stage with the right local model loaded (or the backup when it cannot load)
    def stage(self, key: str, fn, minutes: int):
        if not self.mgr or not truthy("STUDIO_LOCAL_MODELS", True):
            self.report["models"][key] = "disabled (backup providers only)"
            return fn()
        with self.mgr.session(key) as r:
            if r:
                self.f.set_runner(r.url, r.spec.label, qwen=r.spec.qwen, timeout=r.spec.timeout,
                                  max_tokens=env_int("STUDIO_LOCAL_MAX_TOKENS", 4500), stage_minutes=env_int(f"STUDIO_STAGE_MIN_{key.upper()}", minutes))
                self.report["models"][key] = r.spec.label
            else:
                self.f.clear_runner()
                self.report["models"][key] = "unavailable: " + self.mgr.disabled.get(key, "?")
                self.report["limits"].append(f"local model {key} not used ({self.mgr.disabled.get(key, '?')[:120]}); backup providers did this stage")
            try:
                return fn()
            finally:
                self.f.clear_runner()

    # ---- stage A
    def stage_a(self):
        sysm, user = prompts_lib.research(self.a.topic)

        def rv(o):
            if not isinstance(o, dict) or len([x for x in o.get("facts", []) if isinstance(x, dict)]) < 3:
                raise ValueError("need at least 3 facts")
        try:
            rs, who = self.f.ask("research", sysm, user, validate=rv, runner_ok=True, max_attempts=6, max_tokens=1800)
            self.report["stages"]["research"] = who
        except PipelineError as e:
            self.report["limits"].append("research skipped: " + str(e)[:140])
            rs = {"angle": self.a.topic, "facts": []}
        wmin, wmax = env_int("STUDIO_WORDS_MIN", self.n * 16), env_int("STUDIO_WORDS_MAX", self.n * 30)
        sysm, user = prompts_lib.script(self.a.topic, self.mode, rs, self.n, wmin, wmax, [])
        obj, who = self.f.ask("script", sysm, user, validate=script_validator(self.n, wmin, wmax), runner_ok=True, max_attempts=10, max_tokens=3500)
        self.report["stages"]["script"] = who
        return rs, obj

    # ---- voices (between A and B; no LLM)
    def voices(self, script_obj, art):
        voices = casting.cast_voices([{"id": a["id"], "tags": a["tags"]} for a in art])
        res = []
        for i, s in enumerate(script_obj["scenes"]):
            lines = ([{"speaker": "narrator", "text": s["narration"]}] if s["narration"] else []) + [{"speaker": d["speaker"], "text": d["text"]} for d in s["dialogue"]]
            tl = casting.make_scene_voice(lines, voices, self.work / f"voice_{i}.wav", self.work / f"line_{i}.mp3")
            res.append(tl)
            log("voice", f"scene {i + 1}: {tl['dur']:.1f}s, {len(lines)} line(s), {', '.join(sorted(set(tl['sources'])))}")
        self.report["voices"] = voices
        return res

    # ---- stage B
    def stage_b(self, script_obj, art):
        cast_info = [{"id": a["id"], "name": a["name"], "tags": a["tags"]} for a in art]
        sysm, user = prompts_lib.storyboard(self.a.topic, self.mode, script_obj, cast_info, self.n)
        obj, who = self.f.ask("storyboard", sysm, user, validate=board_validator(self.n, [a["id"] for a in art], self.mode), runner_ok=True, max_attempts=8, max_tokens=5000)
        self.report["stages"]["storyboard"] = who
        return obj

    # ---- stage C (one scene)
    def compose(self, i, board, script_obj, art, vo, fix="", prev=""):
        sb, pal = board["scenes"][i], board["style"]["palette"]
        actors = [a["id"] for a in art]
        refs = [{k: v for k, v in a.items() if k in ("id", "peep", "pose", "variant")} for a in art if a["id"] in {x["id"] for x in sb["actors"]}]
        narr = " ".join([script_obj["scenes"][i]["narration"]] + [d["text"] for d in script_obj["scenes"][i]["dialogue"]])
        dur = vo["dur"] + 0.4

        def v(o):
            prog = scene_program.normalize(o, mode=self.mode, lib=self.lib, dur=dur, actors=actors, palette=pal, scene_idx=i)
            have = {l.get("actor") for l in prog["layers"] if l.get("actor")}
            for a in sb["actors"]:                                  # a weak model may forget a character: put it back
                if a["id"] not in have:
                    art_a = next(x for x in art if x["id"] == a["id"])
                    prog["layers"].insert(0, scene_program.normalize({"layers": [actor_layer(a, art_a, self.mode)]}, mode=self.mode, lib=self.lib, dur=dur, actors=actors, palette=pal, scene_idx=i)["layers"][0])
            return prog
        sysm, user = prompts_lib.scene_program(self.mode, self.lib.prompt_listing(self.mode), pal, sb, narr, refs, dur, fix, prev)
        prog, who = self.f.ask("scene_program", sysm, user, validate=v, runner_ok=True, max_attempts=8, max_tokens=2500)
        self.report["stages"].setdefault("scene_program", {})[str(i + 1)] = who
        if not prog.get("background") or prog["background"]["kind"] not in scene_program.BG_KINDS:
            prog["background"] = {"kind": sb["setting"]}
        prog["background"]["kind"] = sb["setting"] if sb["setting"] in scene_program.BG_KINDS else prog["background"]["kind"]
        return prog

    def fallback(self, i, board, art, vo):
        sb = board["scenes"][i]
        cast = [a for a in art if a["id"] in {x["id"] for x in sb["actors"]}] or art[:1]
        cast = [{"id": a["id"], "peep": a.get("peep"), "pose": a.get("pose")} for a in cast]
        prog = scene_program.fallback_program(mode=self.mode, lib=self.lib, actors_cast=[{"id": c["id"], "peep": c["peep"] or art[0].get("peep", "farmer")} for c in cast], palette=board["style"]["palette"], dur=vo["dur"] + 0.4)
        prog["background"]["kind"] = sb["setting"]
        for l in prog["layers"]:
            l.setdefault("from", 0.0); l.setdefault("to", vo["dur"] + 0.4); l.setdefault("flip", False)
        return prog

    # ---- program -> renderer payload (+ audio)
    def finalize(self, i, prog, board, vo, art, script_obj):
        sb, pal = board["scenes"][i], board["style"]["palette"]
        dur = round(vo["dur"] + 0.4, 3)
        layers = []
        for L in prog["layers"]:
            c = dict(L)
            if c["type"] in ("peep", "asset", "icon"):
                r = self.lib.resolve(c)
                c.update(svg=r["svg"], vbw=r["w"], vbh=r["h"])
            c["to"] = min(float(c.get("to", dur)), dur)
            layers.append(c)
        if sb["on_screen"] and BN.search(sb["on_screen"]) and not any(l["type"] == "title" for l in layers):
            layers.append({"type": "title", "text": sb["on_screen"], "color": pal["ink"], "x": 0.5, "y": 0.1, "h": 0.1, "anim": "pop", "from": 0.2, "to": min(dur, 3.2), "flip": False})
        pos = {l["actor"]: l for l in layers if l.get("actor")}
        bubbles, speakers = [], []
        for ln in vo["lines"]:
            if ln["speaker"] == "narrator" or ln["speaker"] not in pos:
                continue
            a = pos[ln["speaker"]]
            bubbles.append({"x": a["x"], "y": a["y"] - a["h"] / 2, "text": ln["text"], "start": ln["start"], "end": ln["end"] + 0.1, "side": "left" if a["x"] > 0.5 else "right"})
            speakers.append({"actor": ln["speaker"], "start": ln["start"], "end": ln["end"]})
        env_ = voice.envelope(self.work / f"voice_{i}.wav", FPS)
        if self.mode == "storybook":                                       # storybook shows the line as subtitles only; bubbles are for modern mode
            bubbles = [] if not truthy("STUDIO_STORYBOOK_BUBBLES") else bubbles
        m = modes.MODES[self.mode]
        scale = 0.5 if truthy("STUDIO_DRAFT") else 1
        payload = {"mode": self.mode, "w": int(W * scale), "h": int(H * scale), "durationSec": dur, "palette": pal, "background": prog["background"], "camera": prog["camera"] if prog.get("camera") else sb["camera"],
                   "layers": layers, "bubbles": bubbles, "subs": casting.subtitle_chunks(vo["lines"]), "env": env_, "speakers": speakers, "filters": m["filters"], "fontFile": None}
        pf = self.work / f"program_{i}.json"
        write_json(pf, payload)
        plan = [{"cue": p["cue"], "at": p["at"] * dur, "gain": p["gain"]} for p in sb["sfx_plan"]]
        mix = audio_mix.mix_scene(self.work / f"voice_{i}.wav", dur, plan, sb["ambient"], self.work / f"audio_{i}.wav", seed=i + 3)
        return {"program": pf, "dur": dur, "mix": mix}

    # ---- render
    def render(self, idxs: list[int], info: dict):
        jobs = [{"program": str(info[i]["program"]), "out": str(self.work / f"anim_{i}.mp4")} for i in idxs]
        jf = self.work / "jobs.json"
        write_json(jf, jobs)
        font = next((str(p) for p in Path(env("MICROFLOW_FONT_DIR", str(ROOT / ".fonts"))).glob("*Bengali*.ttf")), None) or next((str(p) for p in Path(env("MICROFLOW_FONT_DIR", str(ROOT / ".fonts"))).glob("*.ttf")), None)
        cmd = ["node", str(ROOT / "video_engine" / "render_lib.mjs"), "--jobs", str(jf)] + (["--font", font] if font else []) + (["--draft"] if truthy("STUDIO_DRAFT") else [])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=env_int("STUDIO_RENDER_TIMEOUT", 5400))
        log("render", (r.stderr or "")[-300:].strip().replace("\n", " | "))
        for i in idxs:
            anim = self.work / f"anim_{i}.mp4"
            if not anim.exists() or anim.stat().st_size < 2000:
                raise PipelineError(f"render of scene {i + 1} failed: {(r.stderr or '')[-240:]}")
            seg = self.work / f"seg_{i}.mp4"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(anim), "-i", str(self.work / f"audio_{i}.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                            "-vf", f"scale={W}:{H}", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{info[i]['dur']:.3f}", "-movflags", "+faststart", str(seg)], check=True, timeout=600)

    # ---- QC (pixel + audio + structure; no vision model)
    def check(self, i, info, prog):
        seg = self.work / f"seg_{i}.mp4"
        dur = qc.probe_duration(seg)
        frames = qc.extract_frames(seg, dur, 4, self.work)
        issues = audio_issues = qc.audio_issues(self.work / f"audio_{i}.wav", dur)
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
        if not any(l.get("actor") for l in prog["layers"]) and self.mode == "storybook":
            issues.append({"type": "wrong_content", "severity": "minor", "detail": "no character on stage"})
        major = [x for x in issues if x["severity"] == "major"]
        return {"pass": not major, "issues": issues, "fix_hint": "; ".join(x["detail"] for x in major)[:240]}

    # ---- main
    def run(self):
        w, out, n = self.work, self.out, self.n
        rs, script_obj = self.stage("gemma", self.stage_a, 60)
        art = assign_art(script_obj["cast"], self.lib, self.mode)
        vo = self.voices(script_obj, art)
        board = self.stage("qwen14", lambda: self.stage_b(script_obj, art), 60)
        write_json(out / "plan.json", {"research": rs, "script": script_obj, "storyboard": board, "art": art})
        progs, info = {}, {}

        def compose_all():
            for i in range(n):
                try:
                    progs[i] = self.compose(i, board, script_obj, art, vo[i])
                except PipelineError as e:
                    self.report["limits"].append(f"scene {i + 1}: no model produced a valid scene program; built-in cast layout used ({str(e)[:90]})")
                    progs[i] = self.fallback(i, board, art, vo[i])
                info[i] = self.finalize(i, progs[i], board, vo[i], art, script_obj)
        # qwen8 stays loaded for the QC repair loop; everything runs inside ONE qwen8 session
        with_c = self.mgr.session("qwen8") if (self.mgr and truthy("STUDIO_LOCAL_MODELS", True)) else None
        state = {"tries": {i: 0 for i in range(n)}, "qc": {}}
        ctx = with_c if with_c else _NullCtx()
        with ctx as r:
            if r:
                self.f.set_runner(r.url, r.spec.label, qwen=True, timeout=r.spec.timeout, max_tokens=env_int("STUDIO_LOCAL_MAX_TOKENS", 4500), stage_minutes=env_int("STUDIO_STAGE_MIN_QWEN8", 150))
                self.report["models"]["qwen8"] = r.spec.label
            elif self.mgr and truthy("STUDIO_LOCAL_MODELS", True):
                self.report["models"]["qwen8"] = "unavailable: " + self.mgr.disabled.get("qwen8", "?")
                self.report["limits"].append(f"local model qwen8 not used ({self.mgr.disabled.get('qwen8', '?')[:120]}); backup providers composed the scenes")
            try:
                compose_all()
                self.render(list(range(n)), info)
                for rnd in range(env_int("STUDIO_SCENE_RETRIES", 2) + 1):
                    bad = []
                    for i in range(n):
                        state["qc"][i] = self.check(i, info[i], progs[i])
                        if not state["qc"][i]["pass"]:
                            bad.append(i)
                    log("qc", f"round {rnd + 1}: {n - len(bad)}/{n} scenes pass" + (f"; redo {[b + 1 for b in bad]}" if bad else ""))
                    if not bad or rnd == env_int("STUDIO_SCENE_RETRIES", 2):
                        break
                    for i in bad:
                        state["tries"][i] += 1
                        try:
                            progs[i] = self.compose(i, board, script_obj, art, vo[i], state["qc"][i]["fix_hint"] or "make the scene clearer", json.dumps(progs[i]["layers"], ensure_ascii=False)[:2500])
                            info[i] = self.finalize(i, progs[i], board, vo[i], art, script_obj)
                            self.render([i], info)
                        except Exception as e:  # noqa: BLE001 - keep the previous clip and say so
                            self.report["limits"].append(f"scene {i + 1}: repair failed ({type(e).__name__}); previous clip kept")
            finally:
                self.f.clear_runner()
        for i in range(n):
            q = state["qc"].get(i, {"pass": None, "issues": []})
            self.report["scenes"].append({"scene": i + 1, "regenerations": state["tries"][i], "pass": q["pass"], "issues": q["issues"], "mix": info[i]["mix"], "dropped_layers": progs[i].get("dropped", [])})
            if q["pass"] is False:
                self.report["limits"].append(f"scene {i + 1}: accepted with issues after {state['tries'][i]} repair(s)")
        return self.assemble(script_obj, info)

    def assemble(self, script_obj, info):
        rfp, w, out = self.rfp, self.work, self.out
        joined = w / "joined.mp4"
        rfp.concat_segments([w / f"seg_{i}.mp4" for i in range(self.n)], joined)
        total = rfp.probe_duration(joined)
        bgm, credit = None, ""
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
        credits = self.lib.credit_lines() + ([credit] if credit else [])
        desc = script_obj["description"].strip() + ("\n\n" + "\n".join("Credits: " + c for c in credits) if credits else "")
        write_json(out / "studio_meta.json", {"__studio": True, "video_mode": self.mode, "title": script_obj["title"], "description": desc, "tags": script_obj["tags"], "thumbText": script_obj["thumbText"],
                                               "topic": self.a.topic, "hook": (script_obj["scenes"][0]["narration"] or script_obj["scenes"][0]["dialogue"][0]["text"]),
                                               "hookOptions": [script_obj["title"]], "titleOptions": [script_obj["title"]],
                                               "scenes": [{"text": " ".join([s["narration"]] + [d["text"] for d in s["dialogue"]]).strip(), "voice": s["narration"]} for s in script_obj["scenes"]], "bgmCredit": credit})
        self.report["ai"] = self.f.report()
        self.report["ok"] = True
        write_json(out / "qc_report.json", self.report)
        return 0


class _NullCtx:
    def __enter__(self):
        return None

    def __exit__(self, *a):
        return False


def run(args) -> int:
    for b in ("ffmpeg", "ffprobe", "node"):
        if not shutil.which(b):
            raise SystemExit(f"{b} not found")
    from studio.bundle import load_into_environ
    from studio.common import register_secrets_from_env
    if load_into_environ(env("MF_BUNDLE_FILE")):
        log("bundle", "values loaded from the encrypted bundle (never printed)")
    os.environ.setdefault("STUDIO_BACKUP_PROVIDERS", "google,groq")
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
