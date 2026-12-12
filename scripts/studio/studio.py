#!/usr/bin/env python3
"""MicroFlow Studio - one command, whole video, on a GitHub Actions runner.

  topic -> research -> script -> storyboard + style bible -> per-scene art (AI-written SVG) -> voice -> lip-sync
  -> sound effects -> render -> QC (frames + audio) -> regenerate ONLY failing scenes (bounded) -> music + mix
  -> final video + thumbnail + metadata + honest QC report.

Outputs (in --out): final.mp4, thumb_src.jpg, thumb.jpg, studio_meta.json, qc_report.json, bgm_credit.txt
Caps: STUDIO_SCENE_RETRIES (default 1, hard maximum 1 regeneration per scene), STUDIO_MAX_AI_CALLS (160), per-call max_attempts.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE.parent.parent))

from studio import prompts, qc, sfx, svgsafe, voice                      # noqa: E402
from studio.common import (PipelineError, env, env_int, log, register_secrets_from_env, truthy, write_json)  # noqa: E402
from studio.finder import Finder                                         # noqa: E402

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
BN = re.compile(r"[\u0980-\u09FF]")
DEFAULT_PALETTE = {"bg_top": "#0b0f19", "bg_bottom": "#162036", "accent": "#38bdf8", "accent2": "#f97316",
                   "ink": "#e2e8f0", "light": "#22d3ee"}


def import_rfp(work: Path, scenes: int):
    os.environ["MF_WORK_DIR"] = str(work)
    os.environ["MF_SCENE_COUNT"] = str(scenes)
    import run_full_pipeline as rfp                                       # noqa: WPS433
    return rfp


# ------------------------------------------------------------ validators ----
def make_script_validator(n, wmin, wmax):
    def v(o):
        if not isinstance(o, dict):
            raise ValueError("not an object")
        sc = o.get("scenes")
        if not isinstance(sc, list) or len(sc) != n:
            raise ValueError(f"need exactly {n} scenes")
        words = 0
        for i, s in enumerate(sc):
            t = str(s.get("text", "")).strip()
            if not t or not BN.search(t):
                raise ValueError(f"scene {i + 1}: text missing or not Bangla")
            if re.search(r"[0-9]", t):
                raise ValueError(f"scene {i + 1}: digits in spoken text (write numbers as Bengali words)")
            s["text"] = t
            s["say"] = str(s.get("say") or t).strip()
            s["keywords"] = [k for k in (str(x).strip() for x in (s.get("keywords") or [])) if k and k in t][:4]
            words += len(t.split())
        if not wmin <= words <= wmax:
            raise ValueError(f"total words {words} outside {wmin}-{wmax}")
        for k in ("title", "description", "thumbText"):
            if not str(o.get(k, "")).strip():
                raise ValueError(f"missing {k}")
        o["title"] = str(o["title"]).strip()[:95]
        o["thumbText"] = str(o["thumbText"]).strip()[:30]
        o["tags"] = [str(t) for t in (o.get("tags") or [])][:12] or ["বাংলা", "শর্টস"]
        return o
    return v


def make_board_validator(n):
    def v(o):
        if not isinstance(o, dict) or not isinstance(o.get("scenes"), list) or len(o["scenes"]) != n:
            raise ValueError(f"storyboard needs {n} scenes")
        st = o.get("style") if isinstance(o.get("style"), dict) else {}
        pal = dict(DEFAULT_PALETTE)
        pal.update({k: v for k, v in (st.get("palette") or {}).items() if k in pal and isinstance(v, str) and HEX.match(v)})
        st["palette"], st["theme"] = pal, ("light" if st.get("theme") == "light" else "dark")
        o["style"] = st
        ch = o.get("character") if isinstance(o.get("character"), dict) else {}
        ch["skin"] = ch.get("skin") if HEX.match(str(ch.get("skin", ""))) else "#b9794a"
        ch["shirt"] = ch.get("shirt") if HEX.match(str(ch.get("shirt", ""))) else pal["accent"]
        ap = [int(x) for x in (ch.get("appears_in") or []) if str(x).isdigit()]
        ch["appears_in"] = ap or [1, n]
        o["character"] = ch
        for i, s in enumerate(o["scenes"]):
            s["scene"] = i + 1
            if s.get("visual") not in prompts.VISUALS + ["custom"]:
                s["visual"] = "custom"
            if s.get("camera") not in ("push_in", "pull_out", "pan_left", "pan_right", "static"):
                s["camera"] = "push_in"
            if s.get("emotion") not in ("happy", "surprised", "sad", "thinking"):
                s["emotion"] = "happy"
            s["cards"] = [c for c in (s.get("cards") or []) if isinstance(c, dict) and c.get("title")][:2]
        return o
    return v


# ----------------------------------------------------------------- scenes ----
class Studio:
    def __init__(self, args, rfp, finder: Finder, work: Path, out: Path):
        self.a, self.rfp, self.f, self.work, self.out = args, rfp, finder, work, out
        self.n = args.scenes
        self.retries = max(0, min(env_int("STUDIO_SCENE_RETRIES", 1), 1))      # QC repair: at most ONE regeneration per scene
        self.report = {"started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "stages": {}, "scenes": [], "limits": []}

    # ---- stages
    def research(self):
        sysm, user = prompts.research(self.a.topic, [])
        def v(o):
            if not isinstance(o, dict) or len([x for x in o.get("facts", []) if isinstance(x, dict)]) < 3:
                raise ValueError("need at least 3 facts")
        try:
            obj, who = self.f.ask("research", sysm, user, validate=v, max_attempts=6)
        except PipelineError as e:
            self.report["limits"].append("research skipped: " + str(e)[:160])
            return {"angle": self.a.topic, "facts": []}
        self.report["stages"]["research"] = who
        return obj

    def script(self, rs):
        wmin = env_int("STUDIO_WORDS_MIN", self.n * 14)
        wmax = env_int("STUDIO_WORDS_MAX", self.n * 24)
        sysm, user = prompts.script(self.a.topic, rs, [], self.n, wmin, wmax)
        obj, who = self.f.ask("script", sysm, user, validate=make_script_validator(self.n, wmin, wmax), max_attempts=10)
        self.report["stages"]["script"] = who
        return obj

    def storyboard(self, sc):
        sysm, user = prompts.storyboard(self.a.topic, sc, self.n)
        obj, who = self.f.ask("storyboard", sysm, user, validate=make_board_validator(self.n), max_attempts=8, max_tokens=6000)
        self.report["stages"]["storyboard"] = who
        return obj

    def art(self, idx, board, text, fix_hint="", prev=""):
        """AI-written SVG layers for a 'custom' scene. Returns sanitized layers; raises PipelineError."""
        sc = board["scenes"][idx]
        sysm, user = prompts.scene_art(board["style"], sc, text, fix_hint, prev)
        def v(o):
            layers = svgsafe.sanitize_layers(o.get("layers") if isinstance(o, dict) else None, idx)
            self.test_art(layers, board)
            return {"layers": layers}
        obj, who = self.f.ask("scene_art", sysm, user, validate=v, runner_ok=True, max_attempts=8, max_tokens=5000)
        self.report["stages"].setdefault("art", {})[str(idx + 1)] = who
        return obj

    def test_art(self, layers, board):
        """Render the layers once; reject blank or broken art BEFORE spending time on the full scene."""
        import numpy as np
        from vector_director import illustrators, svg_engine as S
        th = S.theme(board["style"]["theme"], board["style"]["palette"])
        frag = illustrators.studio(1.0, 0.5, {"ai_svg": {"layers": layers}})
        img = S.rasterize(S.svg_doc(S.place(frag, 540, 830, 2.0), "", out_w=270, out_h=480), 270, 480)
        a = np.asarray(img.convert("L"), dtype=np.float32)[75:340]
        if a.std() < 4:
            raise ValueError("art renders as blank")

    def build_scene(self, idx, sc, board, layers):
        st, ch = board["style"], board["character"]
        b = board["scenes"][idx]
        d = {"text": sc["text"], "keywords": sc["keywords"], "theme": st["theme"], "palette": st["palette"],
             "particles": "dust", "camera": b["camera"], "emotion": b["emotion"], "skin": ch["skin"], "shirt": ch["shirt"],
             "seed": idx * 101 + 7}
        if b.get("on_screen"):
            d["title"] = str(b["on_screen"])[:40]
        if b["cards"]:
            d["cards"] = [{"title": str(c["title"])[:28], "value": str(c.get("value", ""))[:18],
                           "color": c.get("color") if HEX.match(str(c.get("color", ""))) else st["palette"]["accent"],
                           "meter": c.get("meter")} for c in b["cards"]]
        show = (idx + 1) in ch["appears_in"]
        if layers:
            d["ai_svg"] = {"layers": layers}
            cp = b.get("character_pose") if isinstance(b.get("character_pose"), dict) else {}
            d["character_pose"] = {"show": show, "x": cp.get("x", -260), "y": cp.get("y", 520), "scale": cp.get("scale", 0.6)}
        elif b["visual"] in prompts.VISUALS:
            d["visual"] = b["visual"]
        else:
            d["visual"] = "character"
        return d

    def produce(self, idx, sc, board, layers, vinfo=None):
        w = self.work
        va = w / f"voice_{idx}.wav"
        if vinfo is None:
            vinfo = voice.make_voice(sc["say"] if self.a.use_say else sc["text"], va)
            if not va.exists():
                va = w / f"voice_{idx}.mp3"
        va = next((p for p in (w / f"voice_{idx}.wav", w / f"voice_{idx}.mp3") if p.exists()), va)
        dur = self.rfp.probe_duration(va) + 0.3
        scene = self.build_scene(idx, sc, board, layers)
        scene["_env"], scene["_env_fps"] = voice.envelope(va, 30), 30
        cue = board["scenes"][idx].get("sfx_cue", "none")
        sfxp = sfx.write_cue(cue, w / f"sfx_{idx}.wav", min(1.2, dur), idx + 1) if cue in sfx.CUES else None
        aud = w / f"audio_{idx}.m4a"
        self.rfp.scene_audio(va, sfxp, dur, aud)
        sj = w / f"scene_{idx}.json"
        sj.write_text(json.dumps(scene, ensure_ascii=False), encoding="utf-8")
        anim = w / f"anim_{idx}.mp4"
        thumb = w / "thumb_raw.jpg" if idx == 0 else None
        cmd = [sys.executable, str(self.rfp.RENDERER), "--idx", str(idx), "--total", str(self.n), "--scene-json", str(sj),
               "--audio", str(aud), "--duration", f"{dur:.3f}", "--out", str(anim)] + (["--thumb", str(thumb)] if thumb else [])
        r = subprocess.run(cmd, capture_output=True, text=True, env=self.rfp.render_env(), timeout=env_int("STUDIO_SCENE_RENDER_TIMEOUT", 900))
        if r.returncode != 0 or not anim.exists():
            raise PipelineError(f"render scene {idx + 1} failed: {(r.stderr or r.stdout)[-300:]}")
        seg = w / f"seg_{idx}.mp4"
        self.rfp.mux_segment(anim, aud, seg)
        return {"seg": seg, "anim": anim, "voice": va, "dur": dur, "vinfo": vinfo, "scene_json": scene}

    # ---- main run
    def run(self):
        w, out = self.work, self.out
        board_cache = {}
        rs = self.research()
        sc = self.script(rs)
        board = self.storyboard(sc)
        write_json(out / "plan.json", {"research": rs, "script": sc, "storyboard": board})
        parts, state = [], {}
        for i in range(self.n):
            layers = None
            if board["scenes"][i]["visual"] == "custom":
                try:
                    layers = self.art(i, board, sc["scenes"][i]["text"])["layers"]
                except PipelineError as e:
                    self.report["limits"].append(f"scene {i + 1}: AI art unavailable, built-in illustration used ({str(e)[:100]})")
                    board["scenes"][i]["visual"] = "character"
            p = self.produce(i, sc["scenes"][i], board, layers)
            state[i] = {"layers": layers, "p": p, "tries": 0}
            log("scene", f"{i + 1}/{self.n} rendered ({p['dur']:.1f}s, voice={p['vinfo']['source']})")

        # ---- QC + bounded regeneration of failing scenes only
        if not self.a.no_qc:
            for rnd in range(self.retries + 1):
                bad = []
                for i in range(self.n):
                    r = qc.review_scene(self.f, board["style"], board["scenes"][i], sc["scenes"][i]["text"],
                                        state[i]["p"]["anim"], state[i]["p"]["voice"], i, w)
                    state[i]["qc"] = r
                    if not r["pass"]:
                        bad.append(i)
                log("qc", f"round {rnd + 1}: {self.n - len(bad)}/{self.n} scenes pass" + (f"; redo {[b + 1 for b in bad]}" if bad else ""))
                if not bad or rnd == self.retries:
                    break
                for i in bad:
                    st = state[i]; st["tries"] += 1
                    hint = st["qc"]["fix_hint"] or "improve clarity"
                    kinds = {x["type"] for x in st["qc"]["issues"]}
                    try:
                        if kinds & {"audio_silent", "mispronunciation"}:
                            st["p"] = self.produce(i, sc["scenes"][i], board, st["layers"])          # new voice attempt
                        else:
                            prev = json.dumps(st["layers"] or [], ensure_ascii=False)
                            board["scenes"][i]["visual"] = "custom"
                            st["layers"] = self.art(i, board, sc["scenes"][i]["text"], hint, prev)["layers"]
                            st["p"] = self.produce(i, sc["scenes"][i], board, st["layers"])
                    except Exception as e:  # noqa: BLE001 - keep the previous clip, say so in the report
                        self.report["limits"].append(f"scene {i + 1}: regeneration failed ({type(e).__name__}); previous clip kept")
        for i in range(self.n):
            q = state[i].get("qc") or {"pass": None, "issues": []}
            self.report["scenes"].append({"scene": i + 1, "regenerations": state[i]["tries"], "pass": q["pass"],
                                          "issues": q["issues"], "vision_reviewed": q.get("vision"),
                                          "voice": state[i]["p"]["vinfo"]["source"]})
            if q["pass"] is False:
                self.report["limits"].append(f"scene {i + 1}: accepted with issues after {state[i]['tries']} regeneration(s)")

        # ---- assemble
        rfp = self.rfp
        joined = w / "joined.mp4"
        rfp.concat_segments([state[i]["p"]["seg"] for i in range(self.n)], joined)
        total = rfp.probe_duration(joined)
        bgm, credit = (None, "")
        try:
            bgm, credit = rfp.fetch_bgm(self.a.category)
        except Exception as e:  # noqa: BLE001
            log("bgm", f"CC0 search unavailable ({type(e).__name__}); using synthesized pad")
        if bgm is None:
            bgm = w / "bgm_synth.wav"; rfp.synth_bgm(total, bgm); credit = ""
        rfp.mix_and_normalize(joined, bgm, total, w / "mix_final.m4a")
        final = out / "final.mp4"
        rfp.mux_final(joined, w / "mix_final.m4a", final)
        raw = w / "thumb_raw.jpg"
        if raw.exists():
            shutil.copy(raw, out / "thumb_src.jpg")
        rfp.make_thumb(raw if raw.exists() else None, sc["thumbText"], out / "thumb.jpg")
        (out / "bgm_credit.txt").write_text(credit or "", encoding="utf-8")
        fa = qc.audio_issues(final)
        self.report["final"] = {"seconds": round(total, 1), "audio_issues": fa, "bytes": final.stat().st_size}
        if any(x["severity"] == "major" for x in fa):
            raise PipelineError("final audio failed QC: " + "; ".join(x["detail"] for x in fa))
        meta = {"__studio": True, "title": sc["title"], "description": sc["description"], "tags": sc["tags"],
                "thumbText": sc["thumbText"], "topic": self.a.topic, "hook": sc["scenes"][0]["text"],
                "hookOptions": [sc["scenes"][0]["text"]], "titleOptions": [sc["title"]],
                "scenes": [{"text": s["text"], "voice": s["text"]} for s in sc["scenes"]], "bgmCredit": credit}
        write_json(out / "studio_meta.json", meta)
        self.report["ai"] = self.f.report()
        self.report["ok"] = True
        write_json(out / "qc_report.json", self.report)
        return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--topic", default=env("STUDIO_TOPIC") or env("MICROFLOW_TOPIC"))
    ap.add_argument("--category", default=env("STUDIO_CATEGORY", ""))
    ap.add_argument("--scenes", type=int, default=env_int("STUDIO_SCENES", 7))
    ap.add_argument("--out", default=env("STUDIO_OUT", "output/studio"))
    ap.add_argument("--mode", default=env("STUDIO_VIDEO_MODE", ""), help="storybook | modern (library pipeline with the 3 local models); empty = legacy pipeline")
    ap.add_argument("--no-qc", action="store_true")
    ap.add_argument("--use-say", action="store_true", default=truthy("STUDIO_USE_SAY", True))
    a = ap.parse_args(argv)
    if not a.topic:
        raise SystemExit("topic is required (--topic or STUDIO_TOPIC)")
    if a.mode.strip() and a.mode.strip().lower() not in ("legacy", "0", "off"):
        from studio import library_pipeline, modes
        a.mode = modes.resolve(a.mode)
        return library_pipeline.run(a)
    for b in ("ffmpeg", "ffprobe"):
        if not shutil.which(b):
            raise SystemExit(f"{b} not found")
    from studio.bundle import load_into_environ
    loaded = load_into_environ(env("MF_BUNDLE_FILE"))
    if loaded:
        log("bundle", f"{loaded} values loaded from the encrypted bundle (never printed)")
    register_secrets_from_env()
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    work = Path(env("MF_WORK_DIR") or Path(os.environ.get("RUNNER_TEMP", "/tmp")) / "studio_work")
    shutil.rmtree(work, ignore_errors=True); work.mkdir(parents=True)
    rfp = import_rfp(work, a.scenes)
    runner = None
    if truthy("STUDIO_RUNNER_MODEL"):
        from studio import runner_llm
        runner = runner_llm.start(work)
    finder = Finder(runner_url=runner[1] if runner else None, runner_label=runner[2] if runner else "runner")
    try:
        return Studio(a, rfp, finder, work, out).run()
    except Exception as e:  # noqa: BLE001
        err = "".join(traceback.format_exception_only(type(e), e)).strip()
        log("error", err)
        write_json(out / "qc_report.json", {"ok": False, "error": err[:800], "ai": finder.report()})
        return 1
    finally:
        if runner:
            runner[0].kill()
        shutil.rmtree(work, ignore_errors=True) if not truthy("STUDIO_KEEP_WORK") else None


if __name__ == "__main__":
    sys.exit(main())
