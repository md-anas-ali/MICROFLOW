"""The Universal Engine: one pipeline for every kind of video.

  restore memory + assets -> classify look (tech | nature | data | story) -> research -> script -> narration (word timings)
  -> VISUAL ROUTING: every scene gets the best generator (blender | manim | remotion | cinematic, see engine/visual)
  -> CC0 assets -> shared 3D world -> per scene: direct -> [blender: write code -> probe -> pixel + vision QC -> fix]
  -> render -> sound -> compose (callouts, subtitles) -> master -> AI-designed thumbnail -> learn -> publish to Releases
"""
from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import config, languages, runtime
from .ai import agents
from .ai.router import Finder
from .assets import library
from .audio import captions, mastering, sfx, soundscape, voice
from .core import PipelineError, env, env_int, log, truthy, write_json
from .design import thumbnail
from .evolution.memory import Memory
from .evolution.releases import ReleaseStore
from .quality import checks
from .render import code_lab, hardware, overlay, typography
from .story import direction, prompts, styles, validators
from .visual import cinematic, comfy
from .visual import dispatch as visual_dispatch
from .visual import director as visual_director

BLENDER_SCENE = Path(__file__).resolve().parent / "render" / "blender_scene.py"
GL_HINTS = ("opengl", "gpu", "egl", "glx", "eevee", "context", "libgl", "display", "failed to create", "gpu_")
W, H, FPS = 1080, 1920, 30
BASE_PALETTES = {"tech": ("#04080c", "#38bdf8", "#fb923c", "#e6f1f7"), "nature": ("#9cc4e8", "#3f8f4e", "#f5b83d", "#ffffff"),
                 "data": ("#0c1626", "#22d3ee", "#f472b6", "#ffffff"), "story": ("#1b1208", "#ffb36b", "#9ec5ff", "#fff3e0"),
                 "zack_3d": ("#05070b", "#22d3ee", "#facc15", "#f1f5f9")}
PALETTE_KEYS = ("bg", "accent", "accent2", "ink")


class UniversalEngine:
    def __init__(self, options, router: Finder, work: Path, out: Path):
        self.o, self.router, self.work, self.out = options, router, work, out
        self.n, self.lang = options.scenes, languages.get(options.language)
        self.report = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "language": self.lang.code, "stages": {}, "scenes": [], "limits": []}
        args = (router, self.report, self.lang)
        self.writer, self.director = agents.ScriptWriter(*args), agents.SceneDirector(*args)
        self.coder, self.critic, self.thumbs = agents.CodeGenerator(*args), agents.VisionCritic(*args), agents.ThumbnailDesigner(*args)
        self.critic.available = truthy("ENGINE_CRITIC", True)
        self.prompter = agents.ScenePrompter(*args)
        self.scene_prompts: list[dict] = []

        self.draft = truthy("ENGINE_DRAFT")
        self.fix_rounds = max(0, env_int("ENGINE_FIX_ROUNDS", 3))
        self.probe_w, self.probe_h, self.probe_samples = 540, 960, 10
        self.frame_s: float | None = None
        self.renderer = (env("ENGINE_BLENDER_ENGINE", "") or "").upper()
        self.style, self.assets, self.pal, self.hints = "tech", {}, {}, {"hdri": [], "models": []}
        self.directives, self.code, self.scores, self.screen_path, self.source, self.fixlog = {}, {}, {}, {}, {}, {}
        self.credits: list[str] = []
        self.gen: dict[int, str] = {}                 # scene -> blender | manim | remotion | cinematic
        self.suppress_subs: set[int] = set()          # scenes whose generator draws its own word-timed subtitles
        aw = env_int("ENGINE_ALT_W", 720) // 2 * 2
        self.alt = {"w": aw, "h": aw * 16 // 9 // 2 * 2, "fps": max(6, min(30, env_int("ENGINE_ALT_FPS", 24)))}
        self.studio = visual_dispatch.VisualStudio(router, self.report, self.lang, work, options.topic)
        voice.reset()

        self.memory_path = work / "memory" / "engine-memory.json"
        self.store = ReleaseStore(work)
        self.store.restore(self.memory_path, library.asset_dir())
        self.memory = Memory(self.memory_path)
        if config.gateway_enabled():                                 # every LLM call goes through the gateway: say early if it is not there
            try:
                if not router.gateway_ok():
                    log("gateway", f"WARNING: FreeLLMAPI gateway not reachable at {config.gateway_base()} - start it (or set FREELLMAPI_BASE_URL)")
            except Exception:  # noqa: BLE001
                pass
        # ---- open-source 3D pipeline: which models this machine can run, and whether FLUX -> Wan 2.2 is usable (Blender stays the fallback renderer)
        self.ml = hardware.detect_ml()
        self.mplan = hardware.plan_models(self.ml, dry_run=config.dry_run())
        self.report["models"] = {"hardware": self.ml, "plan": self.mplan, "toggles": config.summary()}
        ok3d, why3d = self.ai3d_ready()
        visual_director.set_ai3d(self.mplan if ok3d else None, why3d)
        cinematic.set_flux_plan(self.mplan if self.mplan["flux"] != "none" else None)
        if config.video_backend() == "wan" and not ok3d:
            self.report["limits"].append("VIDEO_BACKEND=wan requested but unavailable (" + why3d + "): Blender / cinematic fallback used")
        self.report["stages"]["video_backend"] = "ai3d (FLUX.1 + Wan 2.2 " + self.mplan["wan"] + ")" if ok3d else "fallback: " + why3d
        self.exe: Path | None = None
        self.hw = {"gpu": "", "name": "", "vram_mb": 0, "mode": "off", "note": "Blender not needed yet"}
        self.gpu = ""
        if config.video_backend() == "blender" or (config.video_backend() == "auto" and not ok3d):
            self.ensure_exe()
        elif config.video_backend() == "cinematic":
            os.environ["ENGINE_BLENDER_AVAILABLE"] = "0"
        self.report["hardware"] = {**self.hw, "renderer": self.renderer or "none"}
        self.polyhaven = library.PolyHaven(env("ENGINE_POLYHAVEN_RES", "1k"))
        self.audio_library = library.AudioFetcher() if truthy("ENGINE_ONLINE_AUDIO", True) else None

    # ------------------------------------------------------------------------- open-source 3D pipeline helpers ----
    def ai3d_ready(self) -> tuple[bool, str]:
        if config.video_backend() not in ("auto", "wan"):
            return False, f"VIDEO_BACKEND={config.video_backend()}"
        if not self.mplan["wan_capable"]:
            return False, self.mplan["note"] or "no capable GPU"
        if miss := comfy.have_models(self.mplan):
            return False, "model files missing (" + ", ".join(miss[:3]) + "): run scripts/ci/models.py fetch"
        if not (comfy.up() or (Path(env("COMFYUI_DIR") or Path.home() / "ComfyUI") / "main.py").is_file()):
            return False, "ComfyUI is not installed (COMFYUI_DIR / COMFYUI_URL)"
        return True, ""

    def ensure_exe(self) -> bool:
        """Blender on demand (350 MB download): the fallback renderer, only fetched when a scene really needs it."""
        if self.exe:
            return True
        try:
            self.exe = library.ensure_blender()
        except Exception as e:  # noqa: BLE001
            self.report["limits"].append("Blender unavailable (" + str(e)[:90] + "): cinematic visuals are the fallback")
            os.environ["ENGINE_BLENDER_AVAILABLE"] = "0"
            return False
        self.hw = hardware.detect(self.exe)                          # NVIDIA GPU -> Cycles on OPTIX/CUDA; otherwise optimised EEVEE / Cycles-CPU
        self.gpu = self.hw["gpu"]
        if not self.renderer:
            self.renderer = "CYCLES" if self.gpu else "EEVEE"
        if self.gpu:
            self.probe_w, self.probe_h = 720, 1280
        self.report["hardware"] = {**self.hw, "renderer": self.renderer}
        return True

    def cue_plan(self, i: int) -> list[dict]:
        """Soundscape cues of scene i: the director's own plan + the cues the scene prompter asked for (deduplicated by cue name)."""
        look, sc, dur = styles.STYLES[self.style], self.script["scenes"][i], self.duration(i)
        plan = soundscape.plan_cues(self.directives[i], dur, i == 0, look["sfx_default"], last=i == self.n - 1, hint=f'{sc.get("narration", "")} {sc.get("show", "")}')
        have = {p["cue"] for p in plan}
        for c in (self.scene_prompts[i]["sfx"] if i < len(self.scene_prompts) else []):
            if c["cue"] not in have and len(plan) < soundscape.MAX_CUES:
                plan.append({"cue": c["cue"], "at": c["at"], "gain": 0.3})
                have.add(c["cue"])
        return plan

    def prepare_sfx(self) -> None:
        """Stage 5: TangoFlux renders every cue the video needs once, then is unloaded. Without GPU / licence ack the numpy synth is used (no error)."""
        if config.sfx_backend() == "synth":
            self.report["stages"]["sfx"] = "synth"
            return
        want: dict[str, str] = {}
        for i in range(self.n):
            desc = {c["cue"]: c["description"] for c in (self.scene_prompts[i]["sfx"] if i < len(self.scene_prompts) else [])}
            for p in self.cue_plan(i):
                want.setdefault(p["cue"], desc.get(p["cue"], ""))
        with runtime.stage("stage5-sfx", self.report):
            info = sfx.prepare(want)
        self.report["stages"]["sfx"] = info["backend"] + (f" ({len(info['generated'])} cues)" if info["generated"] else f" ({info['reason']})")
        if info["reason"] and config.sfx_backend() == "tangoflux":
            self.report["limits"].append("SFX_BACKEND=tangoflux requested but: " + info["reason"])

    def render_ai3d_batch(self) -> None:
        """Stages 1b-3: scene prompts (Qwen) -> FLUX.1 keyframes -> Wan 2.2 clips. Scenes that fail go to Blender, then to cinematic."""
        idx = [i for i, g in self.gen.items() if g == "ai3d"]
        if not idx:
            return
        clip_s = (lambda g: g["frames"] / g["fps"])(comfy.video_geometry(self.mplan, config.dry_run()))
        self.scene_prompts = self.prompter.prompts(self.o.topic, self.script, self.style, [self.duration(i) for i in range(self.n)], clip_s)
        write_json(self.out / "scene_prompts.json", self.scene_prompts)
        try:
            failed = self.studio.prerender_ai3d(idx, self.scene_prompts, [self.duration(i) for i in range(self.n)], self.mplan, config.dry_run())
        except PipelineError as e:
            self.report["limits"].append("AI 3D batch failed entirely (" + str(e)[:120] + ")")
            failed = idx
        for i in failed:
            self.gen[i] = "blender" if config.video_backend() != "cinematic" and self.ensure_exe() else "cinematic"
        if failed:
            self.report["limits"].append(f"scenes {[i + 1 for i in failed]}: AI 3D failed, {sorted({self.gen[i] for i in failed})} fallback used")
        self.polyhaven = library.PolyHaven(env("ENGINE_POLYHAVEN_RES", "1k"))
        self.audio_library = library.AudioFetcher() if truthy("ENGINE_ONLINE_AUDIO", True) else None

    # ------------------------------------------------------------------------- blender ----
    def blender(self, prog: dict, name: str, timeout: int) -> tuple[dict, str]:
        program_file, report_file = self.work / f"{name}.json", self.work / f"{name}_report.json"
        write_json(program_file, prog)
        report_file.unlink(missing_ok=True)
        cmd = [str(self.exe), "-b", "--factory-startup", "--python", str(BLENDER_SCENE), "--", str(program_file), str(report_file)]
        if prog.get("engine", "EEVEE") != "CYCLES" and not os.environ.get("DISPLAY") and shutil.which("xvfb-run"):
            cmd = ["xvfb-run", "-a", "-s", "-screen 0 1280x1024x24"] + cmd
        # model-written code runs inside Blender: give it an environment without keys or tokens
        safe = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASS|CRED|AUTH|BUNDLE", k, re.I)}
        safe["PYTHONUNBUFFERED"] = "1"
        if not self.gpu and prog.get("engine", "EEVEE") != "CYCLES":
            safe.setdefault("MESA_GL_VERSION_OVERRIDE", "4.5")      # only a CPU-only box needs Mesa's help to give EEVEE a GL context; real GPUs get no override
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=safe)
            tail = ((r.stdout or "") + (r.stderr or ""))[-900:]
        except subprocess.TimeoutExpired:
            return {"ok": False, "errors": [f"render: Blender timed out after {timeout}s (scene too heavy: fewer objects, fewer segments)"]}, "timeout"
        if report_file.exists():
            try:
                return json.loads(report_file.read_text(encoding="utf-8")), tail
            except ValueError:
                pass
        return {"ok": False, "errors": ["blender produced no report: " + tail[-500:]]}, tail

    def duration(self, i: int) -> float:
        return round(self.voices[i]["dur"] + 0.4, 3)

    def program(self, i: int, code: str, mode: str, **kw) -> dict:
        d = self.directives[i]
        prog = {"mode": mode, "w": self.probe_w, "h": self.probe_h, "fps": FPS, "durationSec": self.duration(i), "samples": self.probe_samples,
                "engine": self.renderer, "gpu": self.gpu, "motion_blur": False, "style": self.run_style, "palette": self.pal, "code": code, "tracks": d["tracks"],
                "camera": d["camera"], "callouts": d["callouts"], "requiredAnchors": d["requiredAnchors"], "requiredTracks": d["requiredTracks"],
                "assets": self.assets, "out_dir": str(self.work / f"b_{i}"), "times": [], "seed": i + 1, **kw}
        if i == 0 and self.style == "zack_3d":                       # the 2-second curiosity hook: dolly zoom + a punch of shake on the first beat
            prog["style"] = {**self.run_style, "rig": {"dolly_zoom": {"t0": 0.0, "t1": 2.0, "zoom": 1.35}, "shake": 0.0035, "shake_hits": [0.05]}}
        Path(prog["out_dir"]).mkdir(parents=True, exist_ok=True)
        return prog

    def overlay_program(self, i: int) -> dict:
        d = self.directives[i]
        kws = self.script["scenes"][i]["keywords"]
        cap = (env("ENGINE_CAPTIONS_STYLE") or str(styles.STYLES[self.style].get("captions") or "zack")).lower()
        words = [w for ln in self.voices[i]["lines"] for w in ln["words"]]
        ass_mode = captions.burn_mode() in ("ass", "off")           # captions.ass is burned later by FFmpeg (or nothing): the per-scene overlay stays clean
        zack = [] if (i in self.suppress_subs or cap != "zack" or ass_mode) else typography.zack_chunks(words, kws)
        return {"lang": self.lang.code, "callouts": d["callouts"], "counters": d["counters"], "subs": [] if (i in self.suppress_subs or zack or ass_mode) else voice.subtitle_chunks(self.voices[i]["lines"]),
                "caption_style": cap, "zack": zack,
                "keywords": kws, "palette": self.pal, "brand": env("ENGINE_BRAND"), "screen_path": self.screen_path.get(i, {})}

    def probe_times(self, i: int) -> list[float]:
        dur, times = self.duration(i), []
        wanted = [(c["from"] + c["to"]) / 2 for c in self.directives[i]["callouts"][:2]] + [dur * f for f in (0.2, 0.5, 0.85)]
        for t in (round(x, 2) for x in wanted):
            if 0.1 < t < dur - 0.1 and all(abs(t - x) > 0.6 for x in times):
                times.append(t)
        return sorted(times)[:3] or [round(dur * 0.5, 2)]

    def probe(self, i: int, code: str) -> dict:
        prog = self.program(i, code, "probe", times=self.probe_times(i))
        timeout = env_int("ENGINE_PROBE_TIMEOUT", 600)
        rep, tail = self.blender(prog, f"probe_{i}", timeout)
        message = " ".join(rep.get("errors", []) + [tail]).lower()
        if self.renderer != "CYCLES" and not rep.get("ok") and any(h in message for h in GL_HINTS) and not any("line " in e for e in rep.get("errors", [])):
            log("blender", "EEVEE has no usable OpenGL here: switching to Cycles (CPU)")
            self.report["limits"].append("EEVEE could not start; Cycles (CPU) used instead")
            self.renderer, self.probe_samples = "CYCLES", 8
            prog.update(engine="CYCLES", samples=8)
            rep, tail = self.blender(prog, f"probe_{i}", timeout)
        rep["_times"] = prog["times"]
        return rep

    # ------------------------------------------------------------------------- stages ----
    def choose_style(self) -> None:
        forced, info = (self.o.style or env("ENGINE_STYLE")).lower(), {}
        if forced in styles.STYLES:
            style = forced
        else:
            try:
                info = self.writer.classify(self.o.topic)
                style = str(info["style"]).lower()
            except PipelineError as e:
                style = styles.classify_keywords(f"{self.o.topic} {self.o.category}")
                self.report["limits"].append(f"AI classifier unavailable, keyword rule chose '{style}' ({str(e)[:70]})")
        self.style = style
        self.report["style"] = style
        picked = info.get("palette") if isinstance(info.get("palette"), dict) else {}
        self.pal = {k: (picked[k] if validators.HEX.match(str(picked.get(k, ""))) else BASE_PALETTES[style][j]) for j, k in enumerate(PALETTE_KEYS)}
        self.run_style = styles.run_style(style, self.pal["accent"], self.pal["bg"])
        if self.draft:
            self.run_style["dof"] = True
        self.hints = {"hdri": [str(x) for x in info.get("hdri_words") or []][:4], "models": [str(x).lower() for x in info.get("model_words") or []][:3]}
        log("style", f"{style}: {styles.STYLES[style]['label']}")

    def gather_assets(self) -> None:
        """Poly Haven (CC0) HDRI, PBR textures and models; every miss degrades to a procedural equivalent."""
        st, found = styles.STYLES[self.style], {"hdri": None, "textures": {}, "models": {}}
        if "blender" not in self.gen.values():
            self.assets = found
            self.report["assets"] = {"external_cc0": [], "hdri": False, "textures": [], "models": [], "skipped": "no Blender scene in this video"}
            return
        if truthy("ENGINE_POLYHAVEN", True):
            hdri = self.polyhaven.hdri(self.hints["hdri"] + st["hdri"]["queries"], st["hdri"]["key"])
            found["hdri"] = str(hdri) if hdri else None
            for kind, words in list(st.get("textures", {}).items())[:3]:
                if maps := self.polyhaven.texture(words, fallback_key=f"tex_{kind}"):
                    found["textures"][kind] = {k: str(v) for k, v in maps.items()}
            if self.style in ("nature", "story"):
                for name in list(dict.fromkeys(self.hints["models"] + st.get("models", [])[:2]))[:4]:
                    if path := self.polyhaven.model([name]):
                        found["models"][name] = str(path)
        self.assets = found
        self.report["assets"] = {"external_cc0": self.polyhaven.used, "hdri": bool(found["hdri"]), "textures": sorted(found["textures"]), "models": sorted(found["models"])}
        if not found["hdri"]:
            self.report["limits"].append("no Poly Haven HDRI reachable: procedural world used")

    def write_script(self) -> None:
        seed = getattr(self.o, "seed", None) or {}
        if len([f for f in seed.get("facts", []) if isinstance(f, dict) and f.get("claim")]) >= 3:
            # researched_topic.json (scripts/trend_researcher.py) already carries web-sourced facts: no second research call
            self.research = {"angle": seed.get("angle") or self.o.topic, "facts": seed["facts"], "avoid": seed.get("avoid", [])}
            self.report["stages"]["research"] = "trend_researcher:" + str(seed.get("method", "file"))
        else:
            self.research = None
            if config.ai_browser_enabled():                      # Stage 0: the headless browser agent researches the topic on the live web first
                try:
                    from .browser import tools as web
                    with runtime.stage("stage0-browser-research", self.report):
                        self.research = web.research_topic(self.router, self.o.topic, memory=self.memory)
                    self.report["stages"]["research"] = self.research.get("method", "browser")
                except Exception as e:  # noqa: BLE001 - no web / no browser: the LLM-only research below still works
                    self.report["limits"].append("browser research skipped: " + str(e)[:140])
                    runtime.release_memory("browser research failed")
        if not getattr(self, "research", None):
            try:
                self.research = self.writer.research(self.o.topic)
            except PipelineError as e:
                self.report["limits"].append("research skipped: " + str(e)[:140])
                self.research = {"angle": self.o.topic, "facts": []}
        pace = styles.STYLES[self.style].get("pacing") or {}
        dw = tuple(pace.get("wps") or ()) or (14, 28)               # words per scene: zack_3d is fast (12-17), everything else as before
        wmin, wmax = env_int("ENGINE_WORDS_MIN", self.n * dw[0]), env_int("ENGINE_WORDS_MAX", self.n * dw[1])
        self.script = None
        if config.brain_enabled():
            try:
                raw_script, src = self.router.ask_creative_brain(
                    self.o.topic,
                    style=self.style,
                    language=self.lang.code,
                    n_scenes=self.n,
                    wmin=wmin,
                    wmax=wmax,
                    loop=bool(styles.STYLES[self.style].get("loop")),
                    facts=(self.research or {}).get("facts") or [],
                )
                hook_max = int(pace.get("hook_max") or 14)
                _validator = validators.script_validator(
                    self.n, wmin, wmax, self.lang,
                    hook_max=hook_max,
                    loop=bool(styles.STYLES[self.style].get("loop")),
                )
                self.script = _validator(raw_script)
                self.report["stages"]["script_source"] = src
                log("brain", f"script ok via {src}")
            except Exception as e:  # noqa: BLE001 - fall back cleanly to default writer (:8000)
                log("brain", f"script fallback to default writer: {e}")
                self.report["limits"].append("creative brain skipped: " + str(e)[:140])
        if self.script is None:
            self.script = self.writer.write(self.o.topic, self.research, self.n, wmin, wmax, self.style, self.memory.lessons_block("script"))
        if not self.script["tags"]:
            self.script["tags"] = ["shorts", self.lang.name]
        if config.ai_browser_enabled() and truthy("ENGINE_FACTCHECK", True):
            self.fact_check_script()

    def fact_check_script(self) -> None:
        """Check the sentences that carry numbers against the web. Contradictions are reported (and stop the run with ENGINE_FACTCHECK_STRICT=1)."""
        claims = [sn.strip() for sc in self.script["scenes"] for sn in re.split(r"(?<=[.!?])\s+", sc["narration"]) if re.search(r"\d", sn)]
        if not claims:
            return
        try:
            from .browser import tools as web
            with runtime.stage("stage0-fact-check", self.report):
                rows = web.fact_check(self.router, claims)
        except Exception as e:  # noqa: BLE001
            self.report["limits"].append("fact check skipped: " + str(e)[:120])
            return
        self.report["fact_check"] = rows
        bad = [r for r in rows if r["verdict"] == "contradicted"]
        if bad:
            self.report["limits"].append(f"{len(bad)} claim(s) contradicted by web sources: " + "; ".join(r["claim"][:60] for r in bad))
            if truthy("ENGINE_FACTCHECK_STRICT"):
                raise PipelineError("fact check failed: " + bad[0]["claim"][:100] + " -> " + bad[0]["evidence"][:100])

    def record_voices(self) -> None:
        with runtime.stage("stage4-voice", self.report):
            self._record_voices()

    def _record_voices(self) -> None:
        self.voices = [voice.narrate(s["narration"], self.work / f"voice_{i}.wav", self.lang, s.get("keywords") or (), i == 0) for i, s in enumerate(self.script["scenes"])]
        used = {v["source"] for v in self.voices}
        if len(used) > 1 and "fake" not in used:
            # the voice engine changed part-way: one narrator for the whole video, so everything is voiced again with the fallback engine
            log("voice", f"mixed narrators {sorted(used)}: re-voicing every scene with edge-tts")
            voice.force_provider("edge")
            try:
                self.voices = [voice.narrate(s["narration"], self.work / f"voice_{i}.wav", self.lang, s.get("keywords") or (), i == 0) for i, s in enumerate(self.script["scenes"])]
                self.report["limits"].append("the first voice engine failed mid-run: all scenes re-voiced with edge-tts")
            except PipelineError as e:
                self.report["limits"].append("mixed narrators kept (re-voice failed: " + str(e)[:80] + ")")
            finally:
                voice.force_provider(None)
        self.report["stages"]["voice"] = sorted({v["source"] for v in self.voices})

    def plan_visuals(self) -> None:
        """Route every scene to the generator that suits it (FreeLLMAPI decides, keyword rules back it up)."""
        self.gen = dict(enumerate(self.studio.plan(self.script, self.style)))
        if not self.exe and not truthy("ENGINE_BLENDER_AVAILABLE", True) or (not self.exe and config.video_backend() == "cinematic"):
            self.gen = {i: ("cinematic" if g == "blender" else g) for i, g in self.gen.items()}

    def design_world(self) -> None:
        if "blender" not in self.gen.values():
            self.world = validators.bible_validator(self.n, dict(self.pal))({"parts": [{"name": "body"}, {"name": "layer_a"}, {"name": "layer_b"}]})
            return
        try:
            self.world = self.director.world(self.o.topic, self.script, self.style, dict(self.pal))
        except PipelineError as e:
            self.report["limits"].append("3D world: default subject used (" + str(e)[:100] + ")")
            self.world = validators.bible_validator(self.n, dict(self.pal))({"parts": [{"name": "body"}, {"name": "layer_a"}, {"name": "layer_b"}]})
        for k in ("accent", "accent2", "ink"):
            self.pal[k] = self.world["style"]["palette"][k]
        self.run_style = styles.run_style(self.style, self.pal["accent"], self.pal["bg"])

    def direct_scene(self, i: int) -> None:
        words, dur = [w for line in self.voices[i]["lines"] for w in line["words"]], self.duration(i)
        if self.gen.get(i, "blender") != "blender":            # 2D / image scenes have no 3D anchors: no director call, plain timing data
            self.directives[i] = direction.normalize_directives({}, words, dur, self.lang)
            return
        try:
            self.directives[i] = self.director.direct(i, self.n, self.o.topic, self.script["scenes"][i], words, self.world, dur, self.style)
        except PipelineError as e:
            self.report["limits"].append(f"scene {i + 1}: director failed, slow orbit used ({str(e)[:90]})")
            self.directives[i] = direction.normalize_directives({}, words, dur, self.lang)

    def review(self, i: int, rep: dict, pixel: list[str]) -> dict | None:
        if not self.critic.available or not rep.get("stills"):
            return None
        stills = [Path(p) for p in rep["stills"]]
        try:
            frames = overlay.composite_stills(stills, rep["_times"][:len(stills)], rep.get("screen", {}), self.overlay_program(i), self.probe_w, self.probe_h)
        except Exception as e:  # noqa: BLE001 - review the raw frames instead
            log("qc", f"overlay composite failed ({type(e).__name__}: {str(e)[:100]})")
            from PIL import Image
            frames = []
            for p in stills:
                buf = io.BytesIO()
                Image.open(p).convert("RGB").save(buf, "JPEG", quality=88)
                frames.append(buf.getvalue())
        pair = prompts.critic(i, self.n, self.o.topic, self.script["scenes"][i]["show"], self.style, self.directives[i], pixel, self.lang)
        return self.critic.review(i, pair, frames)

    def build_scene(self, i: int) -> None:
        scene, d, log_ = self.script["scenes"][i], self.directives[i], self.fixlog.setdefault(i, [])
        fix, previous, best = "", "", None
        hint = prompts.asset_hint(self.style, sorted(self.assets.get("models", {})))
        for attempt in range(self.fix_rounds + 1):
            pair = prompts.scene_code(self.o.topic, i, self.n, scene["narration"], scene["show"], self.world, d, self.duration(i), self.style, hint, self.lang,
                                      fix, previous if fix else "", self.memory.lessons_block(self.style), self.memory.reference_block(self.style, scene["show"]))
            try:
                code = self.coder.write(i, pair)
            except PipelineError as e:
                log_.append({"round": attempt, "error": "no model answered: " + str(e)[:120]})
                break
            previous, rep = code, self.probe(i, code)
            if rep.get("ok") and rep.get("offscreen") and direction.fix_offscreen_camera(d, rep["offscreen"]):
                rep = self.probe(i, code)
            if not rep.get("ok"):
                fix = code_lab.fmt_problems(rep.get("errors", ["unknown error"]), None)
                log_.append({"round": attempt, "stage": "blender", "error": fix[:300]})
                self.memory.lesson(self.style, "error:" + re.sub(r"\W+", " ", fix)[:40], "Blender rejected earlier code: " + fix[:160])
                continue
            times = [x for x in rep.get("frame_s", []) if x]
            if times and self.frame_s is None:
                self.frame_s = sum(times) / len(times)
            pixel = overlay.pixel_issues([Path(p) for p in rep.get("stills", [])])
            verdict = self.review(i, rep, pixel)
            score = verdict["score"] if verdict else (4 if pixel else 7)
            ok = (verdict["ok"] if verdict else True) and not pixel
            log_.append({"round": attempt, "stage": "review", "score": score, "pixel": pixel, "critic": (verdict or {}).get("problems", [])[:3]})
            for p in (verdict or {}).get("problems", []):
                self.memory.lesson(self.style, p["type"], p["fix"] or p["detail"])
            if best is None or score > best[0]:
                best = (score, code, rep)
            if ok:
                break
            fix = code_lab.fmt_problems(pixel, verdict)
        if best is None:
            self.use_fallback(i, (log_[-1].get("error") if log_ else "no code") or "no code")
            return
        self.scores[i], self.code[i], self.source[i] = best[0], best[1], "ai"
        self.memory.add_recipe(self.style, scene["show"], best[1], best[0])

    def use_fallback(self, i: int, why: str) -> None:
        self.report["limits"].append(f"scene {i + 1}: model code never passed ({why[:90]}); procedural fallback used")
        self.code[i], self.source[i] = code_lab.fallback_code(self.directives[i]), "procedural"
        rep = self.probe(i, self.code[i])
        if not rep.get("ok"):
            raise PipelineError(f"scene {i + 1}: even the fallback scene fails: {'; '.join(rep.get('errors', []))[:300]}")

    # ------------------------------------------------------------------------- render ----
    def plan_render(self) -> dict:
        budget = env_int("ENGINE_RENDER_MIN", 70) * 60
        blender_scenes = [i for i in range(self.n) if self.gen.get(i, "blender") == "blender"]
        if not blender_scenes:
            self.report["render_plan"] = {"engine": "none (no Blender scene)", **self.alt}
            return {"w": self.alt["w"], "h": self.alt["h"], "fps": self.alt["fps"], "samples": 1, "fits": True}
        plan = code_lab.plan_render(self.frame_s, self.probe_w * self.probe_h, self.probe_samples, [self.duration(i) for i in blender_scenes], budget,
                                    env_int("ENGINE_BLENDER_W", 360 if self.draft else (1080 if self.gpu else 720)), env_int("ENGINE_BLENDER_SAMPLES", 8 if self.draft else (64 if self.gpu else 24)))
        if env("ENGINE_BLENDER_FPS"):
            plan["fps"] = max(6, min(30, env_int("ENGINE_BLENDER_FPS", plan["fps"])))
        self.report["render_plan"] = {**plan, "engine": self.renderer}
        if not plan["fits"]:
            self.report["limits"].append(f"render budget too small: lowest settings used (est. {plan['est_min']} min)")
        return plan

    def render_scene(self, i: int, plan: dict) -> Path:
        out = self.work / f"frames_{i}"
        shutil.rmtree(out, ignore_errors=True)
        out.mkdir(parents=True)
        dur = self.duration(i)
        prog = self.program(i, self.code[i], "render", w=plan["w"], h=plan["h"], fps=plan["fps"], samples=plan["samples"],
                            motion_blur=truthy("ENGINE_MOTION_BLUR", True), raytrace=truthy("ENGINE_RAYTRACE"), out_dir=str(out), times=[dur * 0.5])
        rep, tail = self.blender(prog, f"render_{i}", env_int("ENGINE_SCENE_TIMEOUT", 3600))
        frames, need = list(out.glob("f_*.jpg")), int(dur * plan["fps"])
        if not rep.get("ok") or len(frames) < max(2, int(need * 0.9)):
            raise PipelineError(f"render of scene {i + 1}: {'; '.join(rep.get('errors', []))[:260] or f'only {len(frames)}/{need} frames'} | {tail[-200:]}")
        self.screen_path[i] = rep.get("screen_path", {})
        return out

    def render_alt(self, i: int) -> Path:
        """Manim / Remotion / cinematic scene -> JPEG frames at self.alt (the same hand-over format Blender uses)."""
        words = [w for line in self.voices[i]["lines"] for w in line["words"]]
        out = self.work / f"frames_{i}"
        info = self.studio.render(self.gen[i], i, self.script["scenes"][i], words, self.duration(i), self.style, self.pal, out,
                                  self.alt["fps"], self.alt["w"], self.alt["h"])
        self.gen[i] = self.source[i] = info["generator"]
        if info["suppress_subs"]:
            self.suppress_subs.add(i)
        self.screen_path[i] = {}
        return out

    def finish_scene(self, i: int, plan: dict) -> Path:
        frames = None
        if self.gen.get(i, "blender") == "blender":
            try:
                frames = self.render_scene(i, plan)
            except PipelineError as e:
                try:
                    if self.source.get(i) == "procedural":
                        raise
                    self.use_fallback(i, str(e))
                    frames = self.render_scene(i, plan)
                except PipelineError as e2:               # Blender cannot draw this scene at all: a cinematic image scene instead of a failed video
                    self.report["limits"].append(f"scene {i + 1}: Blender failed twice, cinematic visuals used ({str(e2)[:90]})")
                    self.gen[i] = "cinematic"
        if frames is None:
            frames = self.render_alt(i)
        fps_in = plan["fps"] if self.gen.get(i, "blender") == "blender" else self.alt["fps"]
        dur, look = self.duration(i), styles.STYLES[self.style]
        audio, segment = self.work / f"audio_{i}.wav", self.work / f"seg_{i}.mp4"
        sc = self.script["scenes"][i]
        cues = self.cue_plan(i)
        soundscape.mix(self.work / f"voice_{i}.wav", dur, cues, look.get("ambient"), audio, self.audio_library, seed=i + 3, credits=self.credits)
        overlay.compose(frames, fps_in, FPS, W, H, dur, self.overlay_program(i), look["grade"], audio, segment,
                        interp=env("ENGINE_INTERP", "blend"), crf=env_int("ENGINE_CRF", 18), threads=env_int("MICROFLOW_FFMPEG_THREADS", 2))
        shutil.rmtree(frames, ignore_errors=True)
        issues = checks.segment_issues(segment, audio, self.work)
        self.report["scenes"].append({"scene": i + 1, "art": self.source[i], "score": self.scores.get(i), "fix_log": self.fixlog.get(i, []), "issues": issues})
        return segment

    def make_thumbnail(self, final: Path) -> None:
        best = max(self.scores, key=lambda k: (self.scores[k], k > 0), default=0)
        design = {"headline": self.script["thumbText"], "scene": best, "moment": 0.55, "side": "left", "accent": None}
        briefs = [{"scene": i + 1, "show": s["show"], "score": self.scores.get(i, 0)} for i, s in enumerate(self.script["scenes"])]
        try:
            design = self.thumbs.design(self.o.topic, self.script["title"], self.script["thumbText"], briefs)
        except PipelineError as e:
            self.report["limits"].append("thumbnail designer unavailable: " + str(e)[:80])
        self.script["thumbText"] = design["headline"]
        i = design["scene"]
        if i not in self.code:                       # only Blender scenes have scene code to re-render as a hero still
            i = best if best in self.code else None
        still = None
        if i is not None:
            prog = self.program(i, self.code[i], "probe", w=1280, h=720, samples=env_int("ENGINE_HERO_SAMPLES", 40),
                                times=[round(self.duration(i) * design["moment"], 2)], out_dir=str(self.work / "hero"))
            rep, _ = self.blender(prog, "hero", env_int("ENGINE_PROBE_TIMEOUT", 600) * 2)
            still = Path(rep["stills"][0]) if rep.get("ok") and rep.get("stills") else None
        if still is None:
            still = self.work / "thumb_frame.jpg"
            mastering.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", str(final), "-frames:v", "1", str(still)], timeout=60)
            if i is not None:
                self.report["limits"].append("hero render failed: a video frame was used for the thumbnail")
        thumbnail.compose(still, design, self.pal["accent"], self.lang, self.out / "thumb.jpg")

    def make_captions(self, final: Path) -> None:
        """Stage 6a: word-level captions.srt / captions.ass (Faster-Whisper on the mastered audio); ENGINE_CAPTIONS_BURN=ass burns them with FFmpeg."""
        offs, t = [], 0.0
        for i in range(self.n):
            offs.append(t)
            t += checks.probe_duration(self.work / f"seg_{i}.mp4")
        fallback = captions.words_from_scenes([[w for ln in v["lines"] for w in ln["words"]] for v in self.voices], offs)
        with runtime.stage("stage6-captions", self.report):
            info = captions.make(final, self.out, self.lang.code, W, H, fallback, self.mplan)
            if info["ass"] and captions.burn_mode() == "ass":
                if captions.ass_supported():
                    burned = self.work / "final_captioned.mp4"
                    captions.burn_ass(final, Path(info["ass"]), burned)
                    shutil.move(str(burned), str(final))
                    info["burned"] = True
                else:
                    self.report["limits"].append("this FFmpeg has no libass: captions.ass written but not burned")
        self.report["captions"] = info

    def assemble(self) -> None:
        joined, mix, final = self.work / "joined.mp4", self.work / "mix_final.m4a", self.out / "final.mp4"
        mastering.concat_segments([self.work / f"seg_{i}.mp4" for i in range(self.n)], joined)
        total = checks.probe_duration(joined)
        online_bgm = self.audio_library and not truthy("ENGINE_SYNTH_BGM") and (self.style != "zack_3d" or truthy("ENGINE_ONLINE_BGM"))   # zack_3d: the procedural dark bed is the signature
        hit = self.audio_library.bgm(styles.STYLES[self.style]["bgm"]) if online_bgm else None
        if hit:
            bgm, credit = hit
            self.credits.insert(0, credit)
        else:
            bgm = self.work / "bgm_synth.wav"
            mastering.synth_bgm(total, bgm)
        mastering.mix_and_normalize(joined, bgm, total, mix)
        mastering.mux_final(joined, mix, final)
        self.make_captions(final)
        problems = checks.audio_issues(final)
        if problems:
            raise PipelineError("final audio failed QC: " + problems[0]["detail"])
        self.make_thumbnail(final)
        credits = [c for c in dict.fromkeys(self.credits) if c]
        (self.out / "bgm_credit.txt").write_text("\n".join(credits), encoding="utf-8")
        s = self.script
        write_json(self.out / "video_meta.json", {
            "title": s["title"], "description": s["description"].strip() + ("\n\nCredits:\n" + "\n".join(credits) if credits else ""),
            "tags": s["tags"], "thumbText": s["thumbText"], "hook": s["hook"], "topic": self.o.topic, "language": self.lang.code, "style": self.style,
            "seconds": round(total, 1), "mode": "3d" if ({"blender", "ai3d"} & set(self.gen.values()) or self.source and "ai3d" in self.source.values()) else "2d", "pipeline": "3d-open", "backends": config.summary(), "visual_plan": [self.gen.get(i) for i in range(self.n)], "scenes": [{"text": x["narration"]} for x in s["scenes"]]})

    # ---------------------------------------------------------------------------- run ----
    def run(self) -> None:
        self.choose_style()
        self.write_script()
        self.record_voices()
        self.plan_visuals()
        self.render_ai3d_batch()
        self.gather_assets()
        self.design_world()
        for i in range(self.n):
            self.direct_scene(i)
            if self.gen.get(i, "blender") == "blender":
                try:
                    self.build_scene(i)
                except PipelineError as e:             # not even the procedural Blender fallback works for this scene
                    self.report["limits"].append(f"scene {i + 1}: Blender unusable, cinematic visuals used ({str(e)[:90]})")
                    self.gen[i] = "cinematic"
            if self.gen[i] != "blender":
                self.source[i] = self.gen[i]
            log("scene", f"{i + 1}/{self.n} {self.gen[i]} - written by {self.source[i]} (score {self.scores.get(i, '-')}/10)")
        write_json(self.out / "plan.json", {"style": self.style, "research": self.research, "script": self.script, "world": self.world, "directives": self.directives})
        runtime.release_memory("scene design")
        self.prepare_sfx()
        plan = self.plan_render()
        for i in range(self.n):
            self.finish_scene(i, plan)
            log("scene", f"{i + 1}/{self.n} rendered")
        self.assemble()

    def learn(self) -> None:
        """Persist what this run learned (also after a failure: failures teach the most)."""
        self.memory.data["render"] = {"engine": self.renderer, "frame_s": self.frame_s}
        self.memory.save()
        self.report["released"] = self.store.publish(self.memory_path, library.asset_dir())
