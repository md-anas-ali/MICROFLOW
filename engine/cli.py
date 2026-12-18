"""`python3 -m engine --topic "..." --language bn` : one command, the whole video."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import traceback
from pathlib import Path

from . import config, languages
from .ai.local_model import LocalModel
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
    router, local = Finder(), LocalModel(work)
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
        if engine:
            try:
                engine.learn()
            except Exception as e:  # noqa: BLE001 - learning must never break a finished video
                log("evolve", f"not saved ({type(e).__name__}: {str(e)[:100]})")
        write_json(out / "qc_report.json", {**report, "ok": ok, "error": error[:800], "ai": router.report()})
        if not truthy("ENGINE_KEEP_WORK"):
            shutil.rmtree(work, ignore_errors=True)
    return 0 if ok else 1
