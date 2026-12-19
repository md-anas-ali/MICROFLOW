"""`python3 -m engine --topic "..." --language bn` : one command, the whole video."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import traceback
from pathlib import Path

from . import config, languages
from .ai.local_model import LocalModel, OllamaModel
from .ai.router import Finder
from .core import env, env_int, log, register_secrets_from_env, truthy, write_json
from .pipeline import UniversalEngine
from .remote.unseal import load_into_environ

DEFAULTS = {"ENGINE_AI_BUDGET_MIN": "55", "ENGINE_CALL_TIMEOUT": "100", "ENGINE_TASK_BUDGET": "300", "ENGINE_REPAIR_ROUNDS": "1", "ENGINE_MAX_AI_CALLS": "260"}


def parse(argv=None):
    ap = argparse.ArgumentParser(prog="engine", description="MicroFlow Universal AI Video Engine")
    ap.add_argument("--topic", default=env("ENGINE_TOPIC"))
    ap.add_argument("--topic-file", default=env("ENGINE_TOPIC_FILE"), help="researched_topic.json from scripts/trend_researcher.py (used when --topic is empty)")
    ap.add_argument("--category", default=env("ENGINE_CATEGORY"))
    ap.add_argument("--language", default=env("ENGINE_LANGUAGE", languages.DEFAULT), help=", ".join(languages.LANGUAGES))
    ap.add_argument("--scenes", type=int, default=env_int("ENGINE_SCENES", 7))
    ap.add_argument("--style", default="", help="force zack_3d | tech | nature | data | story (default: the AI decides, zack_3d when unsure)")
    ap.add_argument("--out", default=env("ENGINE_OUT", "output"))
    ap.add_argument("--dry-run", action="store_true", default=truthy("ENGINE_DRY_RUN"), help="smoke test: 2 scenes, tiny models, short clips, nothing published (also ENGINE_DRY_RUN=1)")
    ap.add_argument("--print-config", action="store_true", help="print the resolved backends / hardware plan as JSON and exit")
    return ap, ap.parse_args(argv)


def main(argv=None) -> int:
    ap, options = parse(argv)
    options.seed = None
    if not options.topic.strip() and options.topic_file:
        try:
            data = json.loads(Path(options.topic_file).read_text(encoding="utf-8"))
            options.topic = str(data["topic"]).strip()
            options.category = options.category or str(data.get("category", ""))
            options.seed = {"angle": data.get("angle", ""), "facts": data.get("facts", []), "avoid": data.get("avoid", []), "method": data.get("method", "file")}
            log("topic", f"researched topic loaded from {options.topic_file}: {options.topic[:90]}")
        except (OSError, ValueError, KeyError) as e:
            ap.error(f"--topic-file {options.topic_file} is not usable ({type(e).__name__}: {e})")
    if options.print_config:
        from .render import hardware
        hw = hardware.detect_ml()
        print(json.dumps({"toggles": config.summary(), "hardware": hw, "plan": hardware.plan_models(hw, dry_run=options.dry_run)}, indent=2))
        return 0
    if options.dry_run:                                       # one switch for the whole smoke test (read by config.dry_run() everywhere)
        os.environ["ENGINE_DRY_RUN"] = "1"
        options.scenes = min(options.scenes, 2)
        os.environ.setdefault("ENGINE_DRAFT", "1")
        os.environ.setdefault("ENGINE_NO_PUBLISH", "1")
    if not options.topic.strip():
        ap.error("--topic (or ENGINE_TOPIC) is required")
    if not 1 <= options.scenes <= 12:
        ap.error("--scenes must be between 1 and 12")
    try:
        options.language = languages.get(options.language).code
    except ValueError as e:
        ap.error(str(e))
    for binary in ("ffmpeg", "ffprobe"):
        if not shutil.which(binary):
            raise SystemExit(f"{binary} not found")
    for key, value in DEFAULTS.items():
        os.environ.setdefault(key, value)
    if load_into_environ(env("MF_BUNDLE_FILE")):
        log("bundle", "values loaded from the encrypted bundle (never printed)")
    register_secrets_from_env()

    out = Path(options.out)
    work = Path(env("MF_WORK_DIR") or Path(env("RUNNER_TEMP", "/tmp")) / "engine_work")
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    out.mkdir(parents=True, exist_ok=True)
    router = Finder()
    if config.uses_ollama():                                  # LLM_BACKEND=ollama|auto -> Stage 1 runs on Qwen 2.5 served by Ollama
        from .render import hardware
        if config.llm_backend() == "auto" and not router.gateway_ok():
            config.set_effective_llm("ollama")                # gateway not answering: Ollama is the only route (no wasted retries)
            log("llm", "LLM_BACKEND=auto: gateway not reachable, using Ollama")
        plan = hardware.plan_models(hardware.detect_ml(), dry_run=options.dry_run)
        for k, v in {"ENGINE_LOCAL_MAX_TOKENS": "4200", "ENGINE_LOCAL_CALL_TIMEOUT": "600", "ENGINE_CALL_TIMEOUT": "240", "ENGINE_TASK_BUDGET": "900"}.items():
            os.environ.setdefault(k, v)
        local = OllamaModel(work, plan["llm"])
        router.set_local(local.start, local.stop)
    else:
        local = LocalModel(work)
        if truthy("ENGINE_LOCAL_MODELS", True) and not config.gateway_strict():    # strict (default): the FreeLLMAPI gateway is the only LLM route
            router.set_local(local.start, local.stop)
    engine, ok, error = None, False, ""
    try:
        engine = UniversalEngine(options, router, work, out)
        engine.run()
        ok = True
    except Exception as e:  # noqa: BLE001 - always leave a report behind
        error = f"{type(e).__name__}: {e}"
        log("error", error)
        log("error", traceback.format_exc()[-1500:])
    finally:
        router.stop_local()
        report = engine.report if engine else {}
        try:
            from . import runtime
            runtime.release_memory("end of run")
            from .browser import driver as _bd
            _bd.shutdown_all_sync()
        except Exception:  # noqa: BLE001
            pass
        if engine:
            try:
                engine.learn()
            except Exception as e:  # noqa: BLE001 - learning must never break a finished video
                log("evolve", f"not saved ({type(e).__name__}: {str(e)[:100]})")
        write_json(out / "qc_report.json", {**report, "ok": ok, "error": error[:800], "ai": router.report(), "config": config.summary()})
        if not truthy("ENGINE_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1
