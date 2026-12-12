"""Universal 3D video engine (mode "universal3d"): photoreal Blender (EEVEE / Cycles-CPU) instead of Three.js.

  topic -> AUTO-DIRECTOR picks the look (tech | nature | data | story) -> research -> script -> voices (Edge-TTS, word timings)
        -> assets, downloaded once and cached: portable Blender, Poly Haven CC0 HDRI + PBR textures + glTF models
        -> 3D bible (one shared world) -> per scene:
             DIRECTOR (camera, tracks, Bangla callouts, counters; all timed to WORDS)
             ARTIST   (Blender Python written from scratch by the model; the engine ENFORCES bevels + micro-bump on everything)
             SELF-REVIEW LOOP: Blender renders 3 test frames -> pixel checks + the frames WITH the Bangla overlay go to Gemini 2.5 Flash (vision)
                               -> problems (dark, cut text, plain blocks, wrong content) go back to the model as exact fix instructions -> render again
        -> bake + render (DoF bokeh, camera shake, motion blur, bloom) -> overlay (callouts, karaoke subtitles) + cinematic grade
        -> sound synced to the director (Openverse / Wikimedia CC0 clips, synth fallback) -> BGM -> final.mp4 + 3D hero thumbnail

Every external asset is CC0 / public domain and cached under .cache/ (actions/cache). Nothing is stored in the repository.
Honest limits: no GPU on a GitHub runner, so EEVEE runs on Mesa llvmpipe (or Cycles-CPU as automatic fallback); the planner lowers fps / resolution
to fit STUDIO_BLENDER_RENDER_MIN and ffmpeg interpolates back to 30 fps.
"""
from __future__ import annotations

import ast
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

from studio import (blender_assets as BA, blender_audio, blender_overlay as BO, blender_styles as BS, modes, prompts_blender as PB,   # noqa: E402
                    qc, scene3d as S)
from studio.common import PipelineError, env, env_int, log, truthy, write_json                                                      # noqa: E402
from studio.finder import Finder                                                                                                    # noqa: E402
from studio.library_pipeline import FPS, H, W, Pipeline, import_rfp                                                                 # noqa: E402
from studio.pipeline3d import bible_validator, script_validator                                                                     # noqa: E402

RUNNER = HERE / "blender_runner.py"
GL_HINTS = ("opengl", "gpu", "egl", "glx", "eevee", "context", "libgl", "display", "failed to create", "gpu_")
FPS_STEPS = (30, 24, 20, 15, 12, 10, 8, 6)
HARD = {"dark", "missing_subject", "cut_off", "blown_out"}


# ------------------------------------------------------------------------------ pure helpers ----
def extract_py(raw: str) -> str:
    t = str(raw or "").strip()
    m = re.findall(r"```(?:python|py)?\s*\n(.*?)```", t, re.S | re.I)
    t = max(m, key=len) if m else re.sub(r"^```(?:python|py)?\s*|\s*```$", "", t)
    return t.strip()


def py_lint(code: str) -> list[str]:
    """Fast syntax / contract check in plain Python (no Blender start needed). The real sandbox lint runs inside Blender again."""
    errs = []
    if len(code) < 150:
        errs.append("the answer contains no scene code (expected one ```python block defining build(ctx) and update(ctx))")
        return errs
    if len(code) > 26000:
        errs.append(f"the code is too long ({len(code)} chars, limit 26000): write a leaner scene")
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        return [f"line {e.lineno}: SyntaxError: {e.msg}"]
    names = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    for need in ("build", "update"):
        if need not in names:
            errs.append(f"def {need}(ctx) is missing")
    return errs


def even(x: float) -> int:
    return int(round(x / 2.0)) * 2


def plan_render(frame_s: float | None, probe_px: int, probe_samples: int, durs: list[float], budget_s: float, w0: int, samples: int) -> dict:
    """Pick (width, height, render fps, samples) so that the whole render fits the budget. frame_s = seconds per test still at the probe size."""
    total = sum(durs) or 1.0
    pf = frame_s if frame_s and frame_s > 0 else 20.0
    w = w0
    while True:
        h = even(w * 16 / 9)
        cost = max(0.25, pf * (w * h) / probe_px * (samples / max(1, probe_samples)) ** 0.5)
        for fps in FPS_STEPS:
            if total * fps * cost <= budget_s:
                return {"w": even(w), "h": h, "fps": fps, "samples": samples, "cost_s": round(cost, 2), "est_min": round(total * fps * cost / 60, 1), "fits": True}
        if w <= 360:
            fps = FPS_STEPS[-1]
            return {"w": even(w), "h": h, "fps": fps, "samples": max(6, samples // 2), "cost_s": round(cost, 2), "est_min": round(total * fps * cost / 60, 1), "fits": False}
        w = int(w * 0.8)


def critic_validator(o) -> dict:
    if not isinstance(o, dict):
        raise ValueError("not an object")
    probs = []
    for p in (o.get("problems") or [])[:4]:
        if isinstance(p, dict) and p.get("detail"):
            probs.append({"type": str(p.get("type") or "other")[:20], "detail": str(p["detail"])[:140], "fix": str(p.get("fix") or "")[:200]})
    try:
        score = max(0, min(10, int(float(o.get("score", 5)))))
    except (TypeError, ValueError):
        score = 5
    ok = bool(o.get("ok")) and score >= 7 and not any(p["type"] in HARD for p in probs)
    return {"ok": ok, "score": score, "problems": probs}


def fmt_problems(items: list[str], critic: dict | None) -> str:
    lines = [f"- {x}" for x in items]
    if critic:
        lines += [f"- [{p['type']}] {p['detail']}" + (f"  -> FIX: {p['fix']}" if p["fix"] else "") for p in critic["problems"]]
    return "\n".join(lines)[:2400]


FALLBACK_PY = r'''
NAMES = __ANCHORS__
TRACKS = __TRACKS__
S = {}

def build(ctx):
    P = ctx.palette
    acc = P.get('accent', '#38bdf8')
    root = K.group('root', (0, 0, 0.35)); S['root'] = root; S['layers'] = []
    cols = ['#1d2733', '#243447', '#1f3b3a', '#2b2f45', '#33261f']
    n = max(3, min(6, len(NAMES) + 1))
    for i in range(n):
        top = (i == n - 1)
        mat = K.mat(cols[i % len(cols)], metal=0.7, rough=0.32, coat=0.5, lines=top, emit=acc)
        slab = K.box(2.4 - 0.08 * i, 1.6, 0.1, mat, (0, 0, i * 0.16), name='layer%d' % i, bevel=0.014, parent=root)
        K.screws(slab, 4)
        if i == n - 2:
            K.circuit(slab, 2.2 - 0.08 * i, 1.4, 0.05, seed=i + 3)
        K.box(2.41 - 0.08 * i, 1.61, 0.012, K.glow(acc, 2.4), (0, 0, -0.045), name='edge', parent=slab)
        S['layers'].append(slab)
    for k, nm in enumerate(NAMES):
        ctx.anchor(nm, S['layers'][k % n], [0.5 * ((k % 3) - 1), 0.25 * (1 if k % 2 else -1), 0.06])
    S['flow'] = K.flow([[-1.0, 0.5, 0.9], [-0.2, 0.2, 0.5], [0.5, 0.4, 0.2], [1.0, 0.3, 0.7]], count=60, color=acc)

def update(ctx):
    p = ctx.T(TRACKS[0]) if TRACKS else K.smooth(ctx.dur * 0.25, ctx.dur * 0.6, ctx.t)
    for tr in TRACKS[1:]:
        ctx.T(tr)
    K.explode(S['layers'], gap=0.45, p=p)
    S['root'].rotation_euler.z = math.sin(ctx.t * 0.35) * 0.12
    S['flow'].update(ctx.t)
'''


def fallback_code(d: dict | None) -> str:
    d = d or {}
    return FALLBACK_PY.replace("__ANCHORS__", json.dumps(d.get("requiredAnchors") or ["core"])).replace("__TRACKS__", json.dumps(d.get("requiredTracks") or []))


# ------------------------------------------------------------------------------------ pipeline ----
class PipelineBlender(Pipeline):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.draft = truthy("STUDIO_DRAFT")
        self.fix_rounds = max(0, env_int("STUDIO_BLENDER_FIX_ROUNDS", 3))
        self.critic_on = truthy("STUDIO_BLENDER_CRITIC", True)
        self.engine = (env("STUDIO_BLENDER_ENGINE", "EEVEE") or "EEVEE").upper()
        self.exe: Path = BA.ensure_blender()
        self.ph = BA.PolyHaven(env("STUDIO_POLYHAVEN_RES", "1k"))
        self.audio_fetch = BA.AudioFetcher() if truthy("STUDIO_ONLINE_AUDIO", True) else None
        self.credits: list[str] = []
        self.probe_w, self.probe_h, self.probe_samples = 540, 960, 10
        self.frame_s: float | None = None
        self.style, self.assets, self.pal = "tech", {}, {}
        self.dir: dict[int, dict] = {}
        self.code: dict[int, str] = {}
        self.fixlog: dict[int, list] = {}
        self.best_score: dict[int, int] = {}
        self.screen_path: dict[int, dict] = {}
        self.critic_dead = False
        self.report["assets"] = {"stock_or_library_assets_used": 0, "external_cc0": []}

    # ----------------------------------------------------------------------- blender ----
    def _env(self) -> dict:
        e = dict(os.environ)
        e.update({"LIBGL_ALWAYS_SOFTWARE": "1", "GALLIUM_DRIVER": "llvmpipe", "MESA_GL_VERSION_OVERRIDE": "4.5", "MESA_GLSL_VERSION_OVERRIDE": "450", "PYTHONUNBUFFERED": "1"})
        return e

    def blender(self, prog: dict, name: str, timeout: int) -> tuple[dict, str]:
        pf, rf = self.work / f"{name}.json", self.work / f"{name}_report.json"
        write_json(pf, prog)
        rf.unlink(missing_ok=True)
        cmd = [str(self.exe), "-b", "--factory-startup", "--python", str(RUNNER), "--", str(pf), str(rf)]
        if prog.get("engine", "EEVEE") != "CYCLES" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x1024x24"] + cmd
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=self._env())
            tail = ((r.stdout or "") + (r.stderr or ""))[-900:]
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": [f"render: Blender timed out after {timeout}s (scene too heavy: fewer objects, fewer segments)"]}, "timeout"
        if rf.exists():
            try:
                return json.loads(rf.read_text(encoding="utf-8")), tail
            except ValueError:
                pass
        return {"ok": False, "errors": ["blender produced no report: " + tail[-500:]]}, tail

    def _gl_broken(self, rep: dict, tail: str) -> bool:
        if self.engine == "CYCLES":
            return False
        msg = " ".join(rep.get("errors", []) + [tail]).lower()
        return (not rep.get("ok")) and any(h in msg for h in GL_HINTS) and not any("line " in e for e in rep.get("errors", []))

    def program(self, i: int, code: str, mode: str, **kw) -> dict:
        d = self.dir[i]
        dur = round(self.vo[i]["dur"] + 0.4, 3)
        base = {"mode": mode, "w": self.probe_w, "h": self.probe_h, "fps": FPS, "durationSec": dur, "samples": self.probe_samples, "engine": self.engine,
                "motion_blur": False, "style": self.run_style, "palette": self.pal, "code": code, "tracks": d["tracks"], "camera": d["camera"],
                "callouts": d["callouts"], "requiredAnchors": d["requiredAnchors"], "requiredTracks": d["requiredTracks"], "assets": self.assets,
                "out_dir": str(self.work / f"b_{i}"), "times": [], "seed": i + 1}
        base.update(kw)
        Path(base["out_dir"]).mkdir(parents=True, exist_ok=True)
        return base

    def overlay_prog(self, i: int) -> dict:
        d, so = self.dir[i], self.script_obj["scenes"][i]
        return {"callouts": d["callouts"], "counters": d["counters"], "subs": BO_subs(self.vo[i]), "keywords": so["keywords"], "palette": self.pal,
                "brand": env("STUDIO_BRAND", ""), "screen_path": self.screen_path.get(i, {})}

    def probe_times(self, i: int) -> list[float]:
        dur, d = self.vo[i]["dur"] + 0.4, self.dir[i]
        ts = [round((c["from"] + c["to"]) / 2, 2) for c in d["callouts"][:2]]
        ts += [round(dur * f, 2) for f in (0.2, 0.5, 0.85)]
        out = []
        for t in ts:
            if 0.1 < t < dur - 0.1 and all(abs(t - x) > 0.6 for x in out):
                out.append(t)
        return sorted(out)[:3] or [round(dur * 0.5, 2)]

    def run_probe(self, i: int, code: str) -> dict:
        prog = self.program(i, code, "probe", times=self.probe_times(i))
        rep, tail = self.blender(prog, f"probe_{i}", env_int("STUDIO_BLENDER_PROBE_TIMEOUT", 600))
        if self._gl_broken(rep, tail):
            log("blender", "EEVEE could not start on this machine (no usable OpenGL): switching the whole run to Cycles (CPU)")
            self.report["limits"].append("EEVEE could not start (no OpenGL on the runner); Cycles (CPU) used instead")
            self.engine = "CYCLES"
            self.probe_samples = 8
            prog["engine"], prog["samples"] = "CYCLES", 8
            rep, tail = self.blender(prog, f"probe_{i}", env_int("STUDIO_BLENDER_PROBE_TIMEOUT", 600))
        rep["_times"] = prog["times"]
        return rep

    # ----------------------------------------------------------------------- stages ----
    def stage_style(self):
        forced = env("STUDIO_STYLE", "").lower()
        topic = self.a.topic
        info = {}
        if forced in BS.STYLES:
            style = forced
        else:
            sysm, user = PB.classify(topic)

            def v(o):
                if not isinstance(o, dict) or str(o.get("style", "")).lower() not in BS.STYLES:
                    raise ValueError("style must be one of tech|nature|data|story")
                return o
            try:
                info, who = self.f.ask("classify", sysm, user, validate=v, max_attempts=6, max_tokens=700, repair_rounds=1)
                style = str(info["style"]).lower()
                self.report["stages"]["classify"] = who
            except PipelineError as e:
                style = BS.classify_keywords(f"{topic} {self.a.category or ''}")
                self.report["limits"].append(f"auto-director: AI classifier unavailable, keyword rule chose '{style}' ({str(e)[:70]})")
        self.style = style
        self.report["style"] = {"name": style, "label": BS.STYLES[style]["label"], "why": info.get("why", "keyword rule" if not info else "")}
        pal = info.get("palette") if isinstance(info.get("palette"), dict) else {}
        base = {"tech": ("#04080c", "#38bdf8", "#fb923c", "#e6f1f7"), "nature": ("#9cc4e8", "#3f8f4e", "#f5b83d", "#ffffff"),
                "data": ("#0c1626", "#22d3ee", "#f472b6", "#ffffff"), "story": ("#1b1208", "#ffb36b", "#9ec5ff", "#fff3e0")}[style]
        hexre = re.compile(r"^#[0-9a-fA-F]{6}$")
        self.pal = {k: (pal[k] if hexre.match(str(pal.get(k, ""))) else base[j]) for j, k in enumerate(("bg", "accent", "accent2", "ink"))}
        self.run_style = BS.run_style(style, self.pal["accent"], self.pal["bg"])
        if self.draft:
            self.run_style = {**self.run_style, "dof": True}
        self.hints = {"hdri": [str(x) for x in (info.get("hdri_words") or [])][:4], "models": [str(x).lower() for x in (info.get("model_words") or [])][:3]}
        return info

    def stage_assets(self):
        """Poly Haven (CC0): HDRI lighting, PBR textures, glTF models. Everything is cached; every miss degrades to a procedural equivalent."""
        t0, st = time.time(), BS.STYLES[self.style]
        a: dict = {"hdri": None, "textures": {}, "models": {}}
        if truthy("STUDIO_POLYHAVEN", True):
            q = self.hints["hdri"] + st["hdri"]["queries"]
            p = self.ph.hdri(q, st["hdri"]["key"])
            a["hdri"] = str(p) if p else None
            for kind, words in list(st.get("textures", {}).items())[:3]:
                maps = self.ph.texture(words, fallback_key=f"tex_{kind}")
                if maps:
                    a["textures"][kind] = {k: str(v) for k, v in maps.items()}
            for nm in list(dict.fromkeys(self.hints["models"] + (st.get("models") or [])[:2]))[:4]:
                if self.style in ("nature", "story"):
                    mp = self.ph.model([nm])
                    if mp:
                        a["models"][nm] = str(mp)
        self.assets = a
        self.report["assets"]["external_cc0"] = self.ph.used
        self.report["assets"]["hdri"] = bool(a["hdri"])
        self.report["assets"]["pbr_textures"] = sorted(a["textures"])
        self.report["assets"]["models"] = sorted(a["models"])
        if not a["hdri"]:
            self.report["limits"].append("no Poly Haven HDRI reachable: procedural sky / dark studio world used")
        log("assets", f"hdri={'yes' if a['hdri'] else 'no'} textures={sorted(a['textures'])} models={sorted(a['models'])} in {time.time() - t0:.0f}s")

    def stage_script_b(self):
        from studio import prompts_lib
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
        sysm, user = PB.script(self.a.topic, rs, self.n, wmin, wmax, self.style)
        obj, who = self.f.ask("script", sysm, user, validate=script_validator(self.n, wmin, wmax), max_attempts=12, max_tokens=4200, repair_rounds=2)
        self.report["stages"]["script"] = who
        return rs, obj

    def stage_bible_b(self, script_obj):
        base = {"bg": self.pal["bg"], "accent": self.pal["accent"], "accent2": self.pal["accent2"], "ink": self.pal["ink"]}
        sysm, user = PB.bible(self.a.topic, script_obj, self.style)
        try:
            obj, who = self.f.ask("bible3d", sysm, user, validate=bible_validator(self.n, base), max_attempts=8, max_tokens=2600, repair_rounds=1)
            self.report["stages"]["bible"] = who
        except PipelineError as e:
            self.report["limits"].append("3D bible: default subject used (" + str(e)[:100] + ")")
            obj = bible_validator(self.n, base)({"parts": [{"name": "body"}, {"name": "layer_a"}, {"name": "layer_b"}], "style": {}})
        pal = obj["style"]["palette"]
        for k in ("accent", "accent2", "ink"):                                                  # the bible may refine the accents, never the style's bg
            if re.match(r"^#[0-9a-fA-F]{6}$", str(pal.get(k, ""))):
                self.pal[k] = pal[k]
        self.run_style = BS.run_style(self.style, self.pal["accent"], self.pal["bg"])
        return obj

    def make_directives(self, i):
        so, vo = self.script_obj["scenes"][i], self.vo[i]
        words = [w for ln in vo["lines"] for w in ln["words"]]
        dur = vo["dur"] + 0.4
        sysm, user = PB.director(i, self.n, self.a.topic, so["narration"], [w["w"] for w in words], so["show"], so["numbers"], self.bible, dur, self.style)
        try:
            d, who = self.f.ask("director3d", sysm, user, validate=lambda o: S.normalize_directives(o, words, dur), max_attempts=8, max_tokens=3000, repair_rounds=1)
            self.report["stages"].setdefault("director", {})[str(i + 1)] = who
            return d
        except PipelineError as e:
            self.report["limits"].append(f"scene {i + 1}: director failed, slow orbit used ({str(e)[:90]})")
            return S.normalize_directives({}, words, dur)

    # ------------------------------------------------------- artist + self-review loop ----
    @staticmethod
    def _v_code(raw):
        code = extract_py(raw)
        errs = py_lint(code)
        if errs:
            raise ValueError("; ".join(errs))
        return code

    def critique(self, i: int, rep: dict, pre: list[str]) -> dict | None:
        if not self.critic_on or self.critic_dead or not rep.get("stills"):
            return None
        stills = [Path(p) for p in rep["stills"]]
        try:
            ovp = self.overlay_prog(i)
            jpgs = BO.composite_stills(stills, rep["times"][:len(stills)], rep.get("screen", {}), ovp, self.probe_w, self.probe_h)
        except Exception as e:  # noqa: BLE001 - an overlay problem must not kill the scene
            log("critic", f"overlay composite failed ({type(e).__name__}: {str(e)[:100]}); raw frames are reviewed")
            import io
            from PIL import Image
            jpgs = []
            for p in stills:
                b = io.BytesIO()
                Image.open(p).convert("RGB").save(b, "JPEG", quality=88)
                jpgs.append(b.getvalue())
        sysm, user = PB.critic(i, self.n, self.a.topic, self.so_show(i), self.style, self.dir[i], pre)
        try:
            c, who = self.f.ask("critic3d", sysm, user, images=jpgs, validate=critic_validator, max_attempts=4, max_tokens=900, repair_rounds=1, timeout=90)
            self.report["stages"].setdefault("critic", {})[str(i + 1)] = who
            return c
        except PipelineError as e:
            self.critic_dead = True
            self.report["limits"].append("vision self-review unavailable (" + str(e)[:80] + "); pixel checks only")
            return None

    def so_show(self, i):
        return self.script_obj["scenes"][i]["show"]

    def build_scene(self, i: int) -> None:
        d, so, vo = self.dir[i], self.script_obj["scenes"][i], self.vo[i]
        dur, lg = vo["dur"] + 0.4, self.fixlog.setdefault(i, [])
        fix, prev, best = "", "", None                                                            # best = (score, code, rep)
        hint = PB.asset_hint(self.style, sorted(self.assets.get("models", {})))
        for rnd in range(self.fix_rounds + 1):
            sysm, user = PB.scene_code(self.a.topic, i, self.n, so["narration"], so["show"], self.bible, d, dur, self.style, hint, fix, prev if fix else "")
            try:
                code, who = self.f.ask("scene_code3d", sysm, user, json_mode=False, validate=self._v_code, max_attempts=10, max_tokens=12000,
                                       repair_rounds=0, thinking=env_int("STUDIO_3D_THINKING", 1024))
            except PipelineError as e:
                lg.append({"round": rnd, "error": "no model answered: " + str(e)[:120]})
                break
            self.report["stages"].setdefault("scene_code", {})[str(i + 1)] = who
            prev = code
            rep = self.run_probe(i, code)
            if rep.get("offscreen") and rep.get("ok") and S.fix_offscreen_camera(d, rep["offscreen"]):      # camera fix by code, one cheap re-probe
                rep = self.run_probe(i, code)
            if not rep.get("ok"):
                fix = fmt_problems(rep.get("errors", ["unknown error"]), None)
                lg.append({"round": rnd, "stage": "blender", "error": fix[:300]})
                log("blender", f"scene {i + 1}: round {rnd + 1}/{self.fix_rounds + 1} rejected by Blender, error sent back: {fix[:150]!r}")
                continue
            fs = [x for x in rep.get("frame_s", []) if x]
            if fs and self.frame_s is None:
                self.frame_s = sum(fs) / len(fs)
            pre = BO.pixel_issues([Path(p) for p in rep.get("stills", [])])
            c = self.critique(i, rep, pre)
            score = c["score"] if c else (4 if pre else 7)
            ok = (c["ok"] if c else not pre) and not pre
            lg.append({"round": rnd, "stage": "review", "score": score, "pixel": pre, "critic": (c or {}).get("problems", [])[:3]})
            if best is None or score > best[0]:
                best = (score, code, rep)
            if ok:
                break
            fix = fmt_problems(pre, c)
            log("critic", f"scene {i + 1}: round {rnd + 1} score {score}/10 - sent back: {fix[:150]!r}")
        if best is None:
            self.use_fallback(i, (lg[-1].get("error") if lg else "no code") or "no code")
            return
        self.code[i], self.best_score[i] = best[1], best[0]
        self.scene_src[i] = "ai"
        rep = best[2]
        if rep.get("detail"):
            lg.append({"detail": rep["detail"], "stats": rep.get("stats")})

    def use_fallback(self, i: int, why: str):
        self.report["limits"].append(f"scene {i + 1}: model code never passed ({str(why)[:90]}); procedural Blender fallback used")
        self.code[i] = fallback_code(self.dir[i])
        self.scene_src[i] = "procedural"
        rep = self.run_probe(i, self.code[i])
        if not rep.get("ok"):
            raise PipelineError(f"scene {i + 1}: even the built-in fallback scene fails in Blender: {'; '.join(rep.get('errors', []))[:300]}")

    # ------------------------------------------------------------------- render ----
    def plan(self) -> dict:
        durs = [v["dur"] + 0.4 for v in self.vo]
        w0 = env_int("STUDIO_BLENDER_W", 360 if self.draft else 720)
        samples = env_int("STUDIO_BLENDER_SAMPLES", 8 if self.draft else 24)
        budget = env_int("STUDIO_BLENDER_RENDER_MIN", 70) * 60
        p = plan_render(self.frame_s, self.probe_w * self.probe_h, self.probe_samples, durs, budget, w0, samples)
        if env("STUDIO_BLENDER_FPS"):
            p["fps"] = max(6, min(30, env_int("STUDIO_BLENDER_FPS", p["fps"])))
        self.report["render_plan"] = {**p, "probe_frame_s": self.frame_s, "engine": self.engine, "interp": env("STUDIO_BLENDER_INTERP", "blend")}
        if not p["fits"]:
            self.report["limits"].append(f"render budget {budget // 60} min is too small for the CPU runner: lowest settings used (est. {p['est_min']} min)")
        log("plan", f"render {p['w']}x{p['h']} @ {p['fps']} fps (interpolated to {FPS}), {p['samples']} samples, ~{p['cost_s']}s/frame, est. {p['est_min']} min")
        return p

    def render_scene(self, i: int, plan: dict) -> Path:
        out = self.work / f"fr_{i}"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        dur = round(self.vo[i]["dur"] + 0.4, 3)
        prog = self.program(i, self.code[i], "render", w=plan["w"], h=plan["h"], fps=plan["fps"], samples=plan["samples"], motion_blur=truthy("STUDIO_BLENDER_MOTION_BLUR", True),
                            raytrace=truthy("STUDIO_BLENDER_RAYTRACE", False), out_dir=str(out), times=[dur * 0.5])
        rep, tail = self.blender(prog, f"render_{i}", env_int("STUDIO_BLENDER_SCENE_TIMEOUT", 3600))
        frames = sorted(out.glob("f_*.jpg"))
        need = int(dur * plan["fps"])
        if not rep.get("ok") or len(frames) < max(2, int(need * 0.9)):
            raise PipelineError(f"render of scene {i + 1}: {'; '.join(rep.get('errors', []))[:260] or f'only {len(frames)}/{need} frames'} | {tail[-200:]}")
        self.screen_path[i] = rep.get("screen_path", {})
        return out

    def finalize_audio(self, i: int) -> dict:
        d, dur = self.dir[i], round(self.vo[i]["dur"] + 0.4, 3)
        st = BS.STYLES[self.style]
        plan = blender_audio.plan_cues(d, dur, i == 0, st["sfx_default"])
        return blender_audio.mix(self.work / f"voice_{i}.wav", dur, plan, st.get("ambient"), self.work / f"audio_{i}.wav", self.audio_fetch, seed=i + 3, credits=self.credits)

    def compose_scene(self, i: int, frames: Path, plan: dict) -> Path:
        seg, dur = self.work / f"seg_{i}.mp4", round(self.vo[i]["dur"] + 0.4, 3)
        BO.compose(frames, plan["fps"], FPS, W, H, dur, self.overlay_prog(i), BS.STYLES[self.style]["grade"], self.work / f"audio_{i}.wav", seg,
                   interp=env("STUDIO_BLENDER_INTERP", "blend"), crf=env_int("STUDIO_BLENDER_CRF", 18), threads=env_int("MICROFLOW_FFMPEG_THREADS", 2))
        shutil.rmtree(frames, ignore_errors=True)                                              # frames are big: free the disk as we go
        return seg

    def check_b(self, i: int):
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

    # ---------------------------------------------------------------- hero thumbnail ----
    def hero_thumb(self, total: float):
        """A dedicated 1280x720 Blender render (more samples) of the best-looking moment, with the Bangla title - not a blurred crop of the video."""
        out = self.out
        if not self.best_score:
            return False
        cand = [i for i in self.best_score if self.scene_src.get(i) == "ai"] or list(self.best_score)
        i = max(cand, key=lambda k: (self.best_score[k], k > 0))
        d = self.dir[i]
        t = round((d["callouts"][0]["from"] + d["callouts"][0]["to"]) / 2, 2) if d["callouts"] else round((self.vo[i]["dur"] + 0.4) * 0.55, 2)
        prog = self.program(i, self.code[i], "probe", w=1280, h=720, samples=env_int("STUDIO_BLENDER_HERO_SAMPLES", 40), times=[t], out_dir=str(self.work / "hero"))
        rep, _ = self.blender(prog, "hero", env_int("STUDIO_BLENDER_PROBE_TIMEOUT", 600) * 2)
        stills = rep.get("stills") or []
        if not rep.get("ok") or not stills:
            return False
        from PIL import Image, ImageDraw, ImageFilter
        from vector_director import captions
        im = Image.open(stills[0]).convert("RGB").resize((1280, 720), Image.LANCZOS)
        im.save(out / "thumb_src.jpg", "JPEG", quality=92)
        shade = Image.linear_gradient("L").rotate(90).resize((1280, 720)).point(lambda v: int((255 - v) * 0.62))      # dark on the left where the title sits
        im.paste((0, 0, 0), (0, 0), shade)
        text = self.script_obj["thumbText"]
        font = captions.load_font(104, "hind")
        d0 = ImageDraw.Draw(im)
        words, lines, cur = text.split(), [], ""
        for w in words:
            tr = f"{cur} {w}".strip()
            if d0.textlength(tr, font=font) > 700 and cur:
                lines.append(cur)
                cur = w
            else:
                cur = tr
        lines.append(cur)
        y = (720 - len(lines) * 132) // 2
        glow = Image.new("RGBA", im.size, (0, 0, 0, 0))
        gd = ImageDraw.Draw(glow)
        for ln in lines:
            gd.text((60, y), ln, font=font, fill=BO.hex_rgb(self.pal["accent"]) + (200,))
            y += 132
        glow = glow.filter(ImageFilter.GaussianBlur(14))
        im = Image.alpha_composite(im.convert("RGBA"), glow).convert("RGB")
        d1, y = ImageDraw.Draw(im), (720 - len(lines) * 132) // 2
        for ln in lines:
            d1.text((60, y), ln, font=font, fill=(255, 255, 255), stroke_width=7, stroke_fill=(0, 0, 0))
            y += 132
        im.save(out / "thumb.jpg", "JPEG", quality=93)
        return True

    # ----------------------------------------------------------------------- run ----
    def run(self):
        n, w = self.n, self.work
        self.stage_style()
        log("style", f"auto-director chose '{self.style}': {BS.STYLES[self.style]['label']}")
        self.stage_assets()
        rs, self.script_obj = self.stage_script_b()
        self.vo = self.voices(self.script_obj)
        self.bible = self.stage_bible_b(self.script_obj)
        self.scene_src: dict[int, str] = {}
        write_json(self.out / "plan.json", {"style": self.report["style"], "research": rs, "script": self.script_obj, "bible": self.bible})
        for i in range(n):
            self.dir[i] = self.make_directives(i)
            self.build_scene(i)
            log("scene", f"{i + 1}/{n} written by {self.scene_src[i]} (score {self.best_score.get(i, '-')}/10)")
        write_json(self.out / "plan.json", {"style": self.report["style"], "research": rs, "script": self.script_obj, "bible": self.bible, "directives": self.dir})
        plan = self.plan()
        for i in range(n):
            for attempt in (0, 1):
                try:
                    frames = self.render_scene(i, plan)
                    break
                except PipelineError as e:
                    if attempt == 1 or self.scene_src.get(i) == "procedural":
                        raise
                    self.report["limits"].append(f"scene {i + 1}: full render failed ({str(e)[:100]}); procedural fallback used")
                    self.use_fallback(i, str(e))
            mix = self.finalize_audio(i)
            self.compose_scene(i, frames, plan)
            q = self.check_b(i)
            self.report["scenes"].append({"scene": i + 1, "art": self.scene_src.get(i), "score": self.best_score.get(i), "fix_log": self.fixlog.get(i, []), "pass": q["pass"], "issues": q["issues"], "mix": mix})
            if not q["pass"]:
                self.report["limits"].append(f"scene {i + 1}: accepted with issues ({q['fix_hint'][:80]})")
            log("scene", f"{i + 1}/{n} rendered + composed ({self.vo[i]['dur']:.1f}s)")
        self.report["assets"].update(ai_scenes=sum(1 for v in self.scene_src.values() if v == "ai"), code_drawn_scenes=sum(1 for v in self.scene_src.values() if v != "ai"))
        return self.assemble(self.script_obj)

    def assemble(self, script_obj):
        rfp, w, out = self.rfp, self.work, self.out
        joined = w / "joined.mp4"
        rfp.concat_segments([w / f"seg_{i}.mp4" for i in range(self.n)], joined)
        total = rfp.probe_duration(joined)
        bgm, credit = None, ""
        if self.audio_fetch and not truthy("STUDIO_SYNTH_BGM"):
            hit = self.audio_fetch.bgm(BS.STYLES[self.style]["bgm"])
            if hit:
                bgm, credit = hit
        if bgm is None and not truthy("STUDIO_SYNTH_BGM"):
            try:
                bgm, credit = rfp.fetch_bgm(self.a.category or BS.STYLES[self.style]["bgm"])
            except Exception as e:  # noqa: BLE001
                log("bgm", f"CC0 search unavailable ({type(e).__name__}); synthesized pad")
        if bgm is None:
            bgm = w / "bgm_synth.wav"
            rfp.synth_bgm(total, bgm)
        rfp.mix_and_normalize(joined, bgm, total, w / "mix_final.m4a")
        final = out / "final.mp4"
        rfp.mux_final(joined, w / "mix_final.m4a", final)
        ok_thumb = False
        try:
            ok_thumb = self.hero_thumb(total)
        except Exception as e:  # noqa: BLE001
            log("thumb", f"3D hero thumbnail failed ({type(e).__name__}: {str(e)[:120]}); frame thumbnail used")
        if not ok_thumb:
            raw = w / "thumb_raw.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{min(2.0, total / 3):.2f}", "-i", str(final), "-frames:v", "1", "-q:v", "2", str(raw)], timeout=60)
            if raw.exists():
                shutil.copy(raw, out / "thumb_src.jpg")
            rfp.make_thumb(raw if raw.exists() else None, script_obj["thumbText"], out / "thumb.jpg")
            self.report["limits"].append("hero thumbnail: Blender hero render failed, a video frame was used")
        credits = [c for c in dict.fromkeys(([credit] if credit else []) + self.credits) if c]
        (out / "bgm_credit.txt").write_text("\n".join(credits), encoding="utf-8")
        fa = qc.audio_issues(final)
        self.report["final"] = {"seconds": round(total, 1), "audio_issues": fa, "bytes": final.stat().st_size}
        if any(x["severity"] == "major" for x in fa):
            raise PipelineError("final audio failed QC: " + "; ".join(x["detail"] for x in fa))
        desc = script_obj["description"].strip() + (("\n\nCredits:\n" + "\n".join(credits)) if credits else "")
        write_json(out / "studio_meta.json", {"__studio": True, "video_mode": self.mode, "style": self.style, "title": script_obj["title"], "description": desc, "tags": script_obj["tags"],
                                               "thumbText": script_obj["thumbText"], "topic": self.a.topic, "hook": script_obj.get("hook") or script_obj["title"],
                                               "hookOptions": [script_obj.get("hook") or script_obj["title"]], "titleOptions": [script_obj["title"]],
                                               "scenes": [{"text": s["narration"], "voice": s["narration"]} for s in script_obj["scenes"]], "bgmCredit": "; ".join(credits)})
        self.report["ai"] = self.f.report()
        self.report["ok"] = True
        write_json(out / "qc_report.json", self.report)
        return 0


def BO_subs(vo: dict) -> list[dict]:
    from studio import casting
    return casting.subtitle_chunks(vo["lines"])


def run(args) -> int:
    for b in ("ffmpeg", "ffprobe"):
        if not shutil.which(b):
            raise SystemExit(f"{b} not found")
    os.environ["STUDIO_BACKUP_PROVIDERS"] = env("STUDIO_3D_PROVIDERS", "google,groq,cerebras")
    os.environ["STUDIO_LOCAL_MODELS"] = "0"
    for k, v in (("STUDIO_AI_BUDGET_MIN", "55"), ("STUDIO_CALL_TIMEOUT", "100"), ("STUDIO_TASK_BUDGET", "300"), ("STUDIO_REPAIR_ROUNDS", "1"), ("STUDIO_MAX_AI_CALLS", "260")):
        os.environ.setdefault(k, v)
    from studio.bundle import load_into_environ
    from studio.common import register_secrets_from_env
    if load_into_environ(env("MF_BUNDLE_FILE")):
        log("bundle", "values loaded from the encrypted bundle (never printed)")
    register_secrets_from_env()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(env("MF_WORK_DIR") or Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "studio_work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    rfp = import_rfp(work, args.scenes)
    finder = Finder()
    try:
        return PipelineBlender(args, rfp, finder, None, work, out).run()
    except Exception as e:  # noqa: BLE001
        err = f"{type(e).__name__}: {e}"
        log("error", err)
        write_json(out / "qc_report.json", {"ok": False, "error": err[:800], "ai": finder.report(), "mode": args.mode})
        return 1
    finally:
        if not truthy("STUDIO_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)
