"""The same engine in three steps, one per workflow job; the hand-over is the --state folder.

  script : style -> research -> script -> narration -> text-to-video prompts   (CPU, needs the LLM gateway)
  video  : FLUX keyframes -> Wan 2.2 clips                                    (GPU, no LLM)
  finish : sound -> captions -> join -> thumbnail                             (CPU, needs the LLM gateway)
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

STAGE = sys.argv[1] if len(sys.argv) > 1 else ""
if STAGE in ("script", "video", "finish"):
    os.environ["VIDEO_BACKEND"] = "wan" if STAGE == "video" else "cinematic"   # CPU jobs never download Blender

import json
from types import SimpleNamespace

from . import cli, runtime
from .ai.router import Finder
from .core import PipelineError, log, register_secrets_from_env, write_json
from .pipeline import UniversalEngine
from .story import direction, styles
from .visual import dispatch as visual_dispatch


def load(state: Path) -> dict:
    return json.loads((state / "state.json").read_text(encoding="utf-8"))


def save(state: Path, data: dict) -> None:
    write_json(state / "state.json", data)


def make_engine(options, state: Path) -> UniversalEngine:
    work, out = state / "work", state / "output"
    work.mkdir(parents=True, exist_ok=True)
    out.mkdir(parents=True, exist_ok=True)
    return UniversalEngine(options, Finder(), work, out)


def restore(engine: UniversalEngine, d: dict) -> None:
    engine.style, engine.pal, engine.script, engine.voices = d["style"], d["pal"], d["script"], d["voices"]
    engine.research, engine.scene_prompts, engine.world = d["research"], d["prompts"], {}
    engine.run_style = styles.run_style(engine.style, engine.pal["accent"], engine.pal["bg"])
    engine.report.update(d["report"])


def script_stage(argv: list[str], state: Path) -> None:
    _, options = cli.parse(argv)
    options.seed = None
    if not options.topic.strip():
        raise SystemExit("--topic is required")
    e = make_engine(options, state)
    e.choose_style()
    e.write_script()
    e.record_voices()
    durs = [e.duration(i) for i in range(e.n)]
    prompts = e.prompter.prompts(options.topic, e.script, e.style, durs, 5.0)
    save(state, {"options": vars(options), "style": e.style, "pal": e.pal, "script": e.script, "voices": e.voices,
                 "research": e.research, "prompts": prompts, "report": e.report})
    write_json(state / "output" / "scene_prompts.json", prompts)


def video_stage(state: Path) -> None:
    d = load(state)
    e = make_engine(SimpleNamespace(**d["options"]), state)
    restore(e, d)
    direct_t2v = os.environ.get("IMAGE_MODEL", "").lower() == "none" or os.environ.get("WAN_VARIANT", "").lower() == "1.3b_gguf"
    ready, why = e.ai3d_ready()
    if not ready and not direct_t2v:
        raise SystemExit("the AI video model cannot run here: " + why)
    if not ready and direct_t2v:
        log("video", f"bypassing legacy keyframe blocker in direct T2V mode ({why})")
    durs = [e.duration(i) for i in range(e.n)]
    failed = e.studio.prerender_ai3d(list(range(e.n)), e.scene_prompts, durs, e.mplan, bool(d["options"].get("dry_run")))
    for attempt in (1, 2):                      # every scene must be an AI clip: retry the failed ones
        if not failed:
            break
        log("video", f"retry {attempt}: scenes {[i + 1 for i in failed]}")
        failed = e.studio.prerender_ai3d(failed, e.scene_prompts, durs, e.mplan, bool(d["options"].get("dry_run")))
    missing = [i + 1 for i in range(e.n) if i not in e.studio.ai3d]
    if missing:
        raise SystemExit(f"scenes {missing}: AI video failed after retries; stopping (no still-image fallback)")
    d["clips"] = {str(i): {"clips": [Path(c).name for c in v["clips"]], "sources": v["sources"]} for i, v in e.studio.ai3d.items()}
    d["report"] = e.report
    save(state, d)


def finish_stage(state: Path) -> None:
    d = load(state)
    e = make_engine(SimpleNamespace(**d["options"]), state)
    restore(e, d)
    e.studio.ai3d = {int(i): {"clips": [e.work / c for c in v["clips"]], "sources": v["sources"]} for i, v in d["clips"].items()}
    missing = [i + 1 for i in range(e.n) if i not in e.studio.ai3d]
    if missing:
        raise SystemExit(f"scenes {missing} have no AI video clip")
    visual_dispatch.CHAIN["ai3d"] = ["ai3d"]     # no still-image fallback: fail instead
    for i in range(e.n):
        e.gen[i] = e.source[i] = "ai3d"
        words = [w for line in e.voices[i]["lines"] for w in line["words"]]
        e.directives[i] = direction.normalize_directives({}, words, e.duration(i), e.lang)
    ok, error = False, ""
    try:
        e.prepare_sfx()
        plan = e.plan_render()
        for i in range(e.n):
            e.finish_scene(i, plan)
            log("scene", f"{i + 1}/{e.n} finished")
        e.assemble()
        ok = True
    except Exception as x:
        error = f"{type(x).__name__}: {x}"
        raise
    finally:
        write_json(e.out / "qc_report.json", {**e.report, "ok": ok, "error": error[:800]})
        try:
            e.learn()
        except Exception as x:  # noqa: BLE001 - learning must never break a finished video
            log("evolve", f"not saved ({type(x).__name__})")


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[0] not in ("script", "video", "finish") or argv[1] != "--state":
        raise SystemExit("usage: python3 -m engine.stages script|video|finish --state DIR [--topic ... --language bn --scenes 7]")
    for key, value in cli.DEFAULTS.items():
        os.environ.setdefault(key, value)
    register_secrets_from_env()
    state = Path(argv[2]).resolve()
    state.mkdir(parents=True, exist_ok=True)
    try:
        if argv[0] == "script":
            script_stage(argv[3:], state)
        else:
            (video_stage if argv[0] == "video" else finish_stage)(state)
    except PipelineError as x:
        log("error", str(x))
        return 1
    finally:
        runtime.release_memory("end of stage")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
