"""100% procedural 3D explainer pipeline (mode "explainer3d"). No stock image, no SVG library, no model file, no local LLM.

  research -> script (narrator, 'show' brief per scene) -> voices (Edge-TTS, word timings) -> 3D bible (one shared subject)
  -> per scene: DIRECTOR (camera path to named anchors, animation tracks, Bangla callouts, counters; all timed to WORDS)
              + ARTIST (Three.js code written from scratch) with the AUTO-FIX LOOP:
                    model writes code -> Node dry-run with the real three.js (lint, syntax, build, update at 3 times, anchors, tracks,
                    NaN, triangle budget, determinism) -> the exact error goes back to the model -> repeat (STUDIO_3D_FIX_ROUNDS, default 4; this is the Node dry-run, not the browser)
  -> browser stills (3 per scene, WebGL via ANGLE/SwiftShader): renderer / shader errors and blank / black pictures go back the same way,
     but at most ONCE (STUDIO_3D_PREFLIGHT_ROUNDS is capped at 1); if every scene is black the WebGL itself is broken -> stop with a clear error
  -> full render -> QC -> mix -> final.   A scene that still fails after the loop is drawn by CODE (scene3d.fallback_code): nothing breaks.
AI order: Gemini 2.5 Flash -> Groq Llama-3.3-70B -> Cerebras (finder.py). No local model is ever started.
"""
from __future__ import annotations

import os
import re
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(ROOT))

from studio import modes, prompts3d, prompts_lib, qc, scene3d as S, casting, audio_mix      # noqa: E402
from studio.common import PipelineError, env, env_int, log, truthy, write_json                # noqa: E402
from studio.finder import Finder                                                              # noqa: E402
from studio.library_pipeline import FPS, H, W, Pipeline, import_rfp                           # noqa: E402

BN = re.compile(r"[\u0980-\u09FF]")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def script_validator(n: int, wmin: int, wmax: int):
    def v(o):
        if not isinstance(o, dict):
            raise ValueError("not an object")
        sc = o.get("scenes")
        if not isinstance(sc, list) or len(sc) != n:
            raise ValueError(f"need exactly {n} scenes")
        words = 0
        for i, s in enumerate(sc):
            t = str(s.get("narration", "")).strip()
            if not t or not BN.search(t):
                raise ValueError(f"scene {i + 1}: narration missing or not Bangla")
            if re.search(r"[0-9]", t):
                raise ValueError(f"scene {i + 1}: digits in spoken text (write numbers as Bengali words)")
            s["narration"], s["dialogue"], s["beat"] = t, [], ""
            s["show"] = str(s.get("show") or "")[:400]
            s["keywords"] = [k for k in (str(x).strip() for x in (s.get("keywords") or [])) if k and k in t][:3]
            nums = []
            for x in (s.get("numbers") or [])[:1]:
                if isinstance(x, dict) and isinstance(x.get("value"), (int, float)) and not isinstance(x.get("value"), bool) and x["value"] >= 0:
                    nums.append({"value": x["value"], "label": str(x.get("label") or "")[:26]})
            s["numbers"] = nums
            words += len(t.split())
        if not wmin <= words <= wmax:
            raise ValueError(f"total words {words} outside {wmin}-{wmax}")
        first = re.split(r"(?<=[।?!])\s+|\.\.\.\s*", sc[0]["narration"].strip())[0].strip()
        if len(first.split()) > 12:
            raise ValueError(f"the FIRST SENTENCE of scene 1 has {len(first.split())} words: make it a hook of at most 9 words, ending with ? or ! or । (the rest of scene 1 follows as further sentences)")
        if any(first.startswith(b) for b in prompts_lib.BORING_OPENERS):
            raise ValueError("the script starts with a greeting/intro: start inside the picture or with a shocking question")
        for k in ("title", "description", "thumbText"):
            if not str(o.get(k, "")).strip():
                raise ValueError(f"missing {k}")
        o["cast"], o["hook"] = [], first
        o["title"], o["thumbText"] = str(o["title"]).strip()[:95], str(o["thumbText"]).strip()[:30]
        o["tags"] = [str(t) for t in (o.get("tags") or [])][:12] or ["বাংলা", "বিজ্ঞান"]
        return o
    return v


def bible_validator(n: int, base: dict):
    def v(o):
        if not isinstance(o, dict) or not isinstance(o.get("parts"), list) or len(o["parts"]) < 3:
            raise ValueError("need at least 3 parts")
        st = o.get("style") if isinstance(o.get("style"), dict) else {}
        pal = dict(base)
        pal.update({k: x for k, x in (st.get("palette") or {}).items() if k in ("bg", "accent", "accent2", "ink") and isinstance(x, str) and HEX.match(x)})
        o["style"] = {"palette": pal, "mood": str(st.get("mood", ""))[:140]}
        o["parts"] = [{"name": S._name(p.get("name")) or f"part{j}", "what": str(p.get("what", ""))[:140], "size": str(p.get("size", ""))[:40],
                       "color": p.get("color") if HEX.match(str(p.get("color", ""))) else "#445566", "material": str(p.get("material", "metal"))[:12]}
                      for j, p in enumerate(o["parts"][:9]) if isinstance(p, dict)]
        sc = [x for x in (o.get("scenes") or []) if isinstance(x, dict)][:n]
        o["scenes"] = sc + [{"focus": "", "shot": "overview"}] * (n - len(sc))
        o["subject"] = str(o.get("subject", ""))[:200]
        return o
    return v


class Pipeline3D(Pipeline):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.fix_rounds = max(0, env_int("STUDIO_3D_FIX_ROUNDS", 4))
        # browser-still preflight: a scene is sent back to the model AT MOST ONCE (hard ceiling, whatever the environment says)
        self.preflight_rounds = max(0, min(env_int("STUDIO_3D_PREFLIGHT_ROUNDS", 1), 1))
        self.draft = truthy("STUDIO_DRAFT")
        self.k = 0.5 if self.draft else 1.0
        self.scale = 1.0 if self.draft else max(0.4, min(1.0, float(env("STUDIO_3D_SCALE", "0.75") or 0.75)))
        self.dir: dict[int, dict] = {}
        self.code: dict[int, str] = {}
        self.fixlog: dict[int, list] = {}
        self.pal: dict = {}
        self.report["assets"] = {"stock_or_library_assets_used": 0}

    # ------------------------------------------------------------ script ----
    def stage_script3d(self):
        sysm, user = prompts_lib.research(self.a.topic)

        def rv(o):
            if not isinstance(o, dict) or len([x for x in o.get("facts", []) if isinstance(x, dict)]) < 3:
                raise ValueError("need at least 3 facts")
        try:
            rs, who = self.f.ask("research", sysm, user, validate=rv, max_attempts=8, max_tokens=1800, repair_rounds=1)
            self.report["stages"]["research"] = who
        except PipelineError as e:
            self.report["limits"].append("research skipped: " + str(e)[:140])
            rs = {"angle": self.a.topic, "facts": []}
        wmin, wmax = env_int("STUDIO_WORDS_MIN", self.n * 14), env_int("STUDIO_WORDS_MAX", self.n * 28)
        sysm, user = prompts3d.script(self.a.topic, rs, self.n, wmin, wmax)
        obj, who = self.f.ask("script", sysm, user, validate=script_validator(self.n, wmin, wmax), max_attempts=12, max_tokens=4200, repair_rounds=2)
        self.report["stages"]["script"] = who
        return rs, obj

    def stage_bible(self, script_obj):
        base = {"bg": "#06121a", "accent": "#38bdf8", "accent2": "#fb923c", "ink": "#e6f1f7"}
        sysm, user = prompts3d.bible(self.a.topic, script_obj)
        try:
            obj, who = self.f.ask("bible3d", sysm, user, validate=bible_validator(self.n, base), max_attempts=8, max_tokens=2600, repair_rounds=1)
            self.report["stages"]["bible"] = who
        except PipelineError as e:
            self.report["limits"].append("3D bible: default subject used (" + str(e)[:100] + ")")
            obj = bible_validator(self.n, base)({"parts": [{"name": "body"}, {"name": "layer_a"}, {"name": "layer_b"}], "style": {}})
        self.pal = {**modes.MODES[self.mode]["palette"], **obj["style"]["palette"]}
        return obj

    # --------------------------------------------------------- director ----
    @staticmethod
    def words_of(vo: dict) -> list[dict]:
        return [w for ln in vo["lines"] for w in ln["words"]]

    def make_directives(self, i, script_obj, vo, bible):
        s, dur = script_obj["scenes"][i], vo["dur"] + 0.4
        words = self.words_of(vo)
        sysm, user = prompts3d.director(i, self.n, self.a.topic, s["narration"], [w["w"] for w in words], s["show"], s["numbers"], bible, dur)
        try:
            d, who = self.f.ask("director3d", sysm, user, validate=lambda o: S.normalize_directives(o, words, dur), max_attempts=8, max_tokens=3000, repair_rounds=1)
            self.report["stages"].setdefault("director", {})[str(i + 1)] = who
            return d
        except PipelineError as e:
            self.report["limits"].append(f"scene {i + 1}: director failed, slow orbit used ({str(e)[:90]})")
            return S.normalize_directives({}, words, dur)

    # --------------------------------------------------------- program ----
    def program(self, i, d, code, script_obj=None, vo=None):
        dur = round((vo["dur"] if vo else self.vo[i]["dur"]) + 0.4, 3)
        so = script_obj or self.script_obj
        p = {"kind": "explainer3d", "w": int(W * self.k), "h": int(H * self.k), "fps": FPS, "durationSec": dur, "palette": self.pal,
             "post": {"bg": self.pal.get("bg", "#06121a"), "fog": 0.03, "exposure": 1.0, "env": 0.45, "msaa": 0 if self.draft else 4, "vignette": 0.45,
                      "bloom": {"strength": 0.85, "radius": 0.55, "threshold": 0.85}},
             "code": code, "tracks": d["tracks"], "camera": d["camera"], "callouts": d["callouts"], "counters": d["counters"],
             "subs": casting.subtitle_chunks((vo or self.vo[i])["lines"]), "keywords": so["scenes"][i]["keywords"], "fontFile": None,
             "renderScale": self.scale, "brand": env("STUDIO_BRAND", ""), "requiredAnchors": d["requiredAnchors"], "requiredTracks": d["requiredTracks"]}
        return p

    # ------------------------------------------------- artist + AUTO-FIX ----
    @staticmethod
    def _v_code(raw):
        code = S.extract_code(raw)
        errs = S.quick_lint(code)
        if errs:
            raise ValueError("; ".join(errs))
        return code

    def make_code(self, i, fix="", prev=""):
        """Model writes the scene; Node dry-run checks it; errors go back to the model. Returns code or None (after all rounds)."""
        d, so, vo = self.dir[i], self.script_obj["scenes"][i], self.vo[i]
        dur, log_ = vo["dur"] + 0.4, self.fixlog.setdefault(i, [])
        code = prev
        for rnd in range(self.fix_rounds + 1):
            sysm, user = prompts3d.scene_code(self.a.topic, i, self.n, so["narration"], so["show"], self.bible, d, dur, fix, code if fix else "")
            try:
                code, who = self.f.ask("scene3d_code", sysm, user, json_mode=False, validate=self._v_code, max_attempts=10, max_tokens=12000,
                                       repair_rounds=0, thinking=env_int("STUDIO_3D_THINKING", 1024))
            except PipelineError as e:
                log_.append({"round": rnd, "error": "no model answered: " + str(e)[:140]})
                return None
            self.report["stages"].setdefault("scene3d_code", {})[str(i + 1)] = who
            res = S.node_check(self.program(i, d, code), self.work, f"check_{i}")
            if res.get("offscreen") and S.fix_offscreen_camera(d, res["offscreen"]):          # camera correction by code, no model call
                res = S.node_check(self.program(i, d, code), self.work, f"check_{i}")
            for w_ in res.get("warnings", []):
                log("3d", f"scene {i + 1}: {w_}")
            if res["ok"]:
                log_.append({"round": rnd, "ok": True, "stats": res.get("stats", {})})
                return code
            fix = S.format_errors(res)
            log_.append({"round": rnd, "error": fix[:300]})
            log("3d", f"scene {i + 1}: round {rnd + 1}/{self.fix_rounds + 1} failed the dry-run, error sent back to the model: {fix[:160]!r}")
        return None

    def use_fallback(self, i, why):
        self.report["limits"].append(f"scene {i + 1}: model code never passed ({why[:90]}); drawn by code (procedural fallback)")
        self.code[i] = S.fallback_code(self.dir[i])
        self.scene_src[i] = "procedural"

    def build3d(self, i):
        code = self.make_code(i)
        if code is None:
            self.use_fallback(i, (self.fixlog[i][-1].get("error") or "no code"))
        else:
            self.code[i], self.scene_src[i] = code, "ai"
        return self.finalize3d(i)

    def finalize3d(self, i):
        d, vo = self.dir[i], self.vo[i]
        prog = self.program(i, d, self.code[i])
        dur = prog["durationSec"]
        pf = self.work / f"program_{i}.json"
        write_json(pf, prog)
        plan = []
        if i:
            plan.append({"cue": "whoosh", "at": 0.0, "gain": 0.35})
        else:
            plan.append({"cue": "impact", "at": 0.0, "gain": 0.5})
        for c in d["callouts"][:2]:
            plan.append({"cue": "ding", "at": c["from"], "gain": 0.3})
        for tn, ks in list(d["tracks"].items())[:1]:
            if ks and max(abs(k["v"]) for k in ks) > 0.5:
                plan.append({"cue": "rise", "at": ks[0]["t"], "gain": 0.3})
        mix = audio_mix.mix_scene(self.work / f"voice_{i}.wav", dur, plan[:4], None, self.work / f"audio_{i}.wav", seed=i + 3)
        return {"program": pf, "dur": dur, "mix": mix}

    # ----------------------------------------------------- preflight ----
    def preflight3d(self, idxs, info):
        from PIL import Image
        import numpy as np
        at = [float(x) for x in env("STUDIO_3D_STILL_AT", "0.18,0.55,0.9").split(",") if x.strip()]
        jobs = [{"program": str(info[i]["program"]), "out": str(self.work / f"still_{i}_{k}.png"), "frame": int(info[i]["dur"] * FPS * f)} for i in idxs for k, f in enumerate(at)]
        errs = self._node(jobs, stills=True)
        bad: dict[int, str] = {}
        for j in jobs:
            i = int(Path(j["out"]).stem.split("_")[1])
            if i in bad:
                continue
            if j["out"] in errs:
                bad[i] = "the browser renderer crashed on this scene: " + errs[j["out"]]
                continue
            p = Path(j["out"])
            if not p.exists():
                continue
            a = np.asarray(Image.open(p).convert("L").resize((270, 480)), dtype=np.float32)
            body = a[40:380]
            if body.std() < 9:
                bad[i] = "the picture is almost flat: objects are missing, too small or outside the camera view; the hero object must fill the frame and be lit"
            elif float(body.mean()) < 9 or float((body < 12).mean()) > 0.96:
                bad[i] = "the picture is almost completely black: nothing lit is visible (check materials, K.studio, camera target anchors and object scale)"
            elif float(body.mean()) > 235:
                bad[i] = "the picture is blown out white: reduce emissive/K.glow intensity and light strength"
        return bad

    ENV_BLACK = ("BLANK_CANVAS", "CONTEXT_LOST", "almost completely black")

    def _gl_guard(self, bad: dict, total: int) -> None:
        """EVERY scene black / context lost = the headless-Chrome WebGL is broken, not the AI code. Rewriting the scenes would only burn
        LLM calls (and the code fallback would be black too), so stop with a clear message instead of a black video."""
        if total and len(bad) == total and all(any(m in str(v) for m in self.ENV_BLACK) for v in bad.values()):
            raise PipelineError(f"[preflight] 0/{total} scenes OK and all of them are black: the headless-Chrome WebGL (SwiftShader) is not drawing. "
                                f"This is not a scene-code problem. Try MF_GL=angle (or swangle), lower STUDIO_3D_SCALE, then re-run. First error: {str(next(iter(bad.values())))[:300]}")

    def regenerate(self, i, msg, info):
        code = self.make_code(i, msg, self.code[i])
        if code is None:
            self.use_fallback(i, msg)
        else:
            self.code[i], self.scene_src[i] = code, "ai"
        info[i] = self.finalize3d(i)

    # ------------------------------------------------------------ run ----
    def run(self):
        n, w = self.n, self.work
        rs, self.script_obj = self.stage_script3d()
        self.vo = self.voices(self.script_obj)
        self.bible = self.stage_bible(self.script_obj)
        info: dict[int, dict] = {}
        self.scene_src: dict[int, str] = {}
        write_json(self.out / "plan.json", {"research": rs, "script": self.script_obj, "bible": self.bible})
        for i in range(n):
            self.dir[i] = self.make_directives(i, self.script_obj, self.vo[i], self.bible)
            info[i] = self.build3d(i)
            log("scene", f"{i + 1}/{n} written by {self.scene_src[i]} ({len(self.code[i])} chars)")
        write_json(self.out / "plan.json", {"research": rs, "script": self.script_obj, "bible": self.bible, "directives": self.dir})

        bad = self.preflight3d(list(range(n)), info)
        self._gl_guard(bad, n)
        for rnd in range(self.preflight_rounds):
            log("preflight", f"round {rnd + 1}: {n - len(bad)}/{n} scenes OK" + (f"; sent back {[b + 1 for b in bad]}" if bad else ""))
            if not bad:
                break
            for i, msg in bad.items():
                self.fixlog.setdefault(i, []).append({"stage": "stills", "error": msg[:300]})
                self.regenerate(i, msg, info)
            bad = self.preflight3d(list(bad), info)
            self._gl_guard(bad, len(bad))
        for i in bad:
            self.use_fallback(i, bad[i]); info[i] = self.finalize3d(i)

        rb = self.render(list(range(n)), info)
        for rnd in range(min(2, self.fix_rounds)):
            if not rb:
                break
            log("render", f"scenes {[b + 1 for b in rb]} failed to render; error sent back to the model")
            for i, err in rb.items():
                self.fixlog.setdefault(i, []).append({"stage": "render", "error": err[:300]})
                self.regenerate(i, err, info)
            rb = self.render(list(rb), info)
        for i in rb:
            self.use_fallback(i, rb[i]); info[i] = self.finalize3d(i)
        if rb:
            left = self.render(list(rb), info)
            if left:
                raise PipelineError(f"render of scene(s) {[x + 1 for x in left]} failed even with the code-drawn fallback: {next(iter(left.values()))[:240]}")

        for i in range(n):
            q = self.check3d(i, info[i])
            self.report["scenes"].append({"scene": i + 1, "art": self.scene_src.get(i), "fix_log": self.fixlog.get(i, []), "pass": q["pass"], "issues": q["issues"], "mix": info[i]["mix"]})
            if not q["pass"]:
                self.report["limits"].append(f"scene {i + 1}: accepted with issues ({q['fix_hint'][:80]})")
        self.report["assets"].update(ai_scenes=sum(1 for v in self.scene_src.values() if v == "ai"), code_drawn_scenes=sum(1 for v in self.scene_src.values() if v != "ai"))
        return self.assemble(self.script_obj)

    def check3d(self, i, inf):
        seg = self.work / f"seg_{i}.mp4"
        dur = qc.probe_duration(seg)
        issues = qc.audio_issues(self.work / f"audio_{i}.wav", dur)
        from PIL import Image
        import numpy as np
        for f in qc.extract_frames(seg, dur, 3, self.work):
            a = np.asarray(Image.open(f).convert("L").resize((270, 480)), dtype=np.float32)
            if a.std() < 6:
                issues.append({"type": "blank", "severity": "major", "detail": f"{f.name}: frame almost uniform"})
        major = [x for x in issues if x["severity"] == "major"]
        return {"pass": not major, "issues": issues, "fix_hint": "; ".join(x["detail"] for x in major)[:240]}


def run(args) -> int:
    for b in ("ffmpeg", "ffprobe", "node"):
        if not shutil.which(b):
            raise SystemExit(f"{b} not found")
    # cloud only, in this order: Gemini 2.5 Flash -> Groq Llama-3.3-70B -> Cerebras. No local model, nothing heavy is downloaded.
    os.environ["STUDIO_BACKUP_PROVIDERS"] = env("STUDIO_3D_PROVIDERS", "google,groq,cerebras")
    os.environ["STUDIO_LOCAL_MODELS"] = "0"
    for k, v in (("STUDIO_AI_BUDGET_MIN", "40"), ("STUDIO_CALL_TIMEOUT", "100"), ("STUDIO_TASK_BUDGET", "300"), ("STUDIO_REPAIR_ROUNDS", "1")):
        os.environ.setdefault(k, v)
    from studio.bundle import load_into_environ
    from studio.common import register_secrets_from_env
    if load_into_environ(env("MF_BUNDLE_FILE")):
        log("bundle", "values loaded from the encrypted bundle (never printed)")
    register_secrets_from_env()
    out = Path(args.out); out.mkdir(parents=True, exist_ok=True)
    work = Path(env("MF_WORK_DIR") or Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "studio_work")
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    rfp = import_rfp(work, args.scenes)
    finder = Finder()
    try:
        return Pipeline3D(args, rfp, finder, None, work, out).run()
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log("error", err)
        write_json(out / "qc_report.json", {"ok": False, "error": err[:800], "ai": finder.report(), "mode": args.mode})
        return 1
    finally:
        if not truthy("STUDIO_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)
